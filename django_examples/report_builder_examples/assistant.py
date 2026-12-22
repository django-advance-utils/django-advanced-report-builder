"""The example's report assistant: a Claude tool loop over ``advanced_report_builder.ai``.

The helpers look things up, check a plan, build it, draw it and undo it; this module is the part they leave to the
project -- which model, the API key, the tool loop and keeping the conversation. ``run_turn`` answers one message
from the person, calling the tools until the model has nothing more to do. It knows nothing of pages, so a dashboard
chat pod can use it as the chat page does.
"""

import json
import logging
import os
import threading

import anthropic
from django.conf import settings
from django.db import close_old_connections, transaction
from django.urls import reverse

from advanced_report_builder.ai import builder, catalogue, existing, plan, report_settings, rules, verify
from advanced_report_builder.ai.common import _FILTER
from report_builder_examples.models import AssistantChat, AssistantSettings

logger = logging.getLogger(__name__)

#: The chats whose turn is running on a thread of this process. A chat marked running that isn't here lost its
#: thread -- the server restarted mid-turn -- and nothing will ever finish it.
_live = set()
_live_lock = threading.Lock()

#: The most requests to the model one message may take, tools included: a guard against a loop, well above
#: what building a dashboard takes.
MAX_STEPS = 40
MAX_TOKENS = 16000

SYSTEM = """You build and change reports and dashboards in this site's report builder, for the person you are \
talking to. You never write to the database yourself. You look things up with the tools, then hand a plan to \
submit_plan. The plan is checked against the report builder, built, and every report it makes is drawn. If anything \
is wrong, nothing is kept and you get the problems back: fix them and submit again.

How to work:
- Find the report type with list_report_types, then use search_report_type for the columns, fields and filters you \
need. Use only the ids these return; never guess one.
- list_values gives the values a filter's field holds, and count_rows how many rows some filters match. Use them to \
choose filter values, and to check that a report won't be empty or far too big.
- To change, replace or add to existing reports or dashboards, find them with find_existing and read a report with \
read_report first.
- submit_plan's schema has every setting each kind of report takes: a column's, a chart series', a tile's. Read it \
before saying something can't be done, and say so only if no setting there gives it.
- If the request is unclear in a way that changes what you would build, ask one short question. Otherwise build it.
- Once a plan is built, say in a sentence or two what you built. The page shows links to the reports and an Undo \
button, so don't repeat URLs or ids."""


def _object(properties, required=()):
    return {'type': 'object', 'properties': properties, 'required': list(required)}


_REPORT_TYPE = {'type': 'string', 'description': 'The report type slug, from list_report_types.'}
_FILTERS = {'type': 'array', 'items': _FILTER, 'description': 'Filters, as a plan gives them.'}


def tools():
    """The tools the model is offered: lookups, then submit_plan, whose input is the plan itself."""
    return [
        {
            'name': 'list_report_types',
            'description': (
                'Every report type a report can be built on (the data it lists): its slug and name. Also the '
                "project's custom views, if it has any: what a custom report can be drawn by."
            ),
            'input_schema': _object({}),
        },
        {
            'name': 'search_report_type',
            'description': (
                "A report type's columns, pivots, date, number, link and colour fields, a tile's fields, what a "
                "column or a chart's series can be split by (split_by_fields), and filters whose id or label contains "
                'every word of text. Empty text gives the first of each.'
            ),
            'input_schema': _object(
                {'report_type': _REPORT_TYPE, 'text': {'type': 'string', 'description': 'Words to search for.'}},
                ['report_type', 'text'],
            ),
        },
        {
            'name': 'list_values',
            'description': "The values a filter's field holds, most common first, among the rows filters match.",
            'input_schema': _object(
                {'report_type': _REPORT_TYPE, 'filter_id': {'type': 'string'}, 'filters': _FILTERS},
                ['report_type', 'filter_id'],
            ),
        },
        {
            'name': 'count_rows',
            'description': 'How many rows of a report type the filters match (all of them with no filters).',
            'input_schema': _object({'report_type': _REPORT_TYPE, 'filters': _FILTERS}, ['report_type']),
        },
        {
            'name': 'list_targets',
            'description': (
                'The targets a tile is measured against, or a line chart draws (monthly ones): slug, name, type and '
                'period.'
            ),
            'input_schema': _object({}),
        },
        {
            'name': 'list_tags',
            'description': 'The tags a report can be filed under in the list of reports, by name.',
            'input_schema': _object({}),
        },
        {
            'name': 'find_existing',
            'description': (
                'Reports and dashboards whose name contains every word of text, with their ids, and each '
                "dashboard's settings and reports, in order, with their cards. Empty text lists the first of each."
            ),
            'input_schema': _object({'text': {'type': 'string'}}, ['text']),
        },
        {
            'name': 'read_report',
            'description': 'An existing report as a plan describes one: its settings, columns, filters and items.',
            'input_schema': _object({'report_id': {'type': 'integer'}}, ['report_id']),
        },
        {
            'name': 'submit_plan',
            'description': (
                'Build the plan: new reports, changes to existing ones, and what goes on which dashboard. It is '
                'checked, built and drawn, and kept only if all of that works; otherwise you get the problems back.'
            ),
            'input_schema': plan.plan_schema(),
        },
    ]


class ToolError(Exception):
    """A tool call the model can fix: the message goes back to it."""


class Turn:
    """One message from the person, answered: the tools it can call and what they did."""

    def __init__(self, chat, host, meta):
        self.chat = chat
        self.user = chat.user
        self.host = host
        self.meta = meta
        self.catalogues = {}

    def catalogue(self, slug):
        if slug not in self.catalogues:
            try:
                self.catalogues[slug] = catalogue.ReportTypeCatalogue(slug)
            except catalogue.CatalogueError as error:
                raise ToolError(str(error)) from error
        return self.catalogues[slug]

    def query(self, inputs):
        """The query the plan would save for ``inputs['filters']``."""
        filters = inputs.get('filters') or []
        if isinstance(filters, str):
            try:
                filters = json.loads(filters)
            except json.JSONDecodeError:
                filters = None
        if not isinstance(filters, list) or not all(isinstance(entry, dict) for entry in filters):
            raise ToolError('filters must be a list of filter objects.')
        errors = []
        query = rules._query(self.catalogue(inputs['report_type']), filters, 'filters', errors)
        if errors:
            raise ToolError('\n'.join(errors))
        return query

    # --- The tools -----------------------------------------------------------------------------------
    def list_report_types(self, inputs):
        found = {'report_types': catalogue.report_types()}
        if views := catalogue.custom_views():
            found['custom_views'] = views
        return found, 'Listed the report types'

    def search_report_type(self, inputs):
        found = self.catalogue(inputs['report_type']).search(inputs.get('text', ''))
        return found, f'Searched {inputs["report_type"]} for "{inputs.get("text", "")}"'

    def list_values(self, inputs):
        try:
            values = self.catalogue(inputs['report_type']).distinct_values(inputs['filter_id'], self.query(inputs))
        except catalogue.CatalogueError as error:
            raise ToolError(str(error)) from error
        return values, f'Listed the values of {inputs["filter_id"]}'

    def count_rows(self, inputs):
        count = self.catalogue(inputs['report_type']).count_rows(self.query(inputs))
        return {'rows': count}, f'Counted {inputs["report_type"]} rows: {count}'

    def list_targets(self, inputs):
        return catalogue.targets(), 'Listed the targets'

    def list_tags(self, inputs):
        return report_settings.tag_names(), 'Listed the tags'

    def find_existing(self, inputs):
        return existing.find(self.user, inputs.get('text', '')), f'Looked for "{inputs.get("text", "")}"'

    def read_report(self, inputs):
        try:
            report = existing.read(self.user, inputs['report_id'])
        except existing.ExistingError as error:
            raise ToolError(str(error)) from error
        return report, f'Read report {inputs["report_id"]}'

    def submit_plan(self, inputs):
        number = len(self.chat.runs) + 1
        with transaction.atomic():
            try:
                resolved = plan.resolve_plan(inputs, user=self.user, catalogues=self.catalogues)
            except plan.PlanErrors as error:
                raise ToolError('The plan was not built:\n' + '\n'.join(error.errors)) from error
            made = builder.build(resolved, request_id=f'chat{self.chat.pk}-{number}')
            problems = verify.check_reports(
                made['reports'] + made['changed'], user=self.user, host=self.host, meta=self.meta
            )
            if problems:
                transaction.set_rollback(True)
                raise ToolError('The plan was built, but not kept, as it would not draw:\n' + '\n'.join(problems))
            run = {
                'number': number,
                'report_ids': [report.pk for report in made['reports']],
                'fingerprints': {str(report.pk): existing.built_fingerprint(report) for report in made['reports']},
                'snapshots': made['snapshots'],
                'layout_changes': made['layout_changes'],
                'created_dashboard_id': made['created_dashboard'].pk if made['created_dashboard'] else None,
                'dashboard_id': made['dashboard'].pk if made['dashboard'] else None,
                'undone': False,
            }
        links = [_report_link(report, 'built') for report in made['reports']]
        links += [_report_link(report, 'changed') for report in made['changed']]
        if made['dashboard']:
            links.append(_dashboard_link(made['dashboard']))
        run['links'] = links
        self.chat.runs.append(run)
        self.chat.save(update_fields=['runs'])
        # Moved, resized or with a card changed: what a plan that only arranges a dashboard changes.
        cards = {change['slot_id'] for change in made['layout_changes'] if 'slot_id' in change}
        result = {'built': [link['name'] for link in links if link['what'] == 'built'],
                  'changed': [link['name'] for link in links if link['what'] == 'changed'],
                  'dashboard': made['dashboard'].name if made['dashboard'] else None}  # fmt: skip
        if cards:
            result['cards_changed'] = len(cards)
        # Made or changed: each by the slug a tile is measured against it by.
        if made_targets := [change['slug'] for change in made['layout_changes'] if 'target_id' in change]:
            result['targets'] = made_targets
        return result, {'run': number, 'links': links}

    def call(self, name, inputs):
        """``(result, what the page shows)``, or :class:`ToolError` -- whatever went wrong, so the model hears of it
        and the turn goes on."""
        if name not in TOOL_NAMES:
            raise ToolError(f'There is no tool "{name}".')
        if not isinstance(inputs, dict):
            raise ToolError(f'{name} takes an object.')
        try:
            return getattr(self, name)(inputs)
        except ToolError:
            raise
        except (catalogue.CatalogueError, existing.ExistingError, verify.CannotCheck) as error:
            raise ToolError(str(error)) from error
        except KeyError as error:
            raise ToolError(f'{name} needs {error.args[0]}.') from error
        except Exception as error:
            logger.exception('Report assistant tool %s failed', name)
            raise ToolError(f'{name} failed: {error.__class__.__name__}: {error}') from error


TOOL_NAMES = {
    'list_report_types', 'search_report_type', 'list_values', 'count_rows', 'list_targets', 'list_tags',
    'find_existing', 'read_report', 'submit_plan',
}  # fmt: skip


def _report_link(report, what):
    url = reverse(settings.REPORT_BUILDER_DETAIL_URL_NAME, kwargs={'slug': report.slug})
    return {'what': what, 'name': report.name, 'url': url}


def _dashboard_link(dashboard):
    url = reverse(settings.REPORT_BUILDER_DASHBOARD_URL_NAME, kwargs={'slug': dashboard.slug})
    return {'what': 'dashboard', 'name': dashboard.name, 'url': url}


# --- The loop ----------------------------------------------------------------------------------------
def client(config):
    """The API client: the key saved on the settings page, or ANTHROPIC_API_KEY (or a sign-in) when there is none."""
    return anthropic.Anthropic(api_key=config.api_key) if config.api_key else anthropic.Anthropic()


def has_key(config):
    return bool(config.api_key or os.environ.get('ANTHROPIC_API_KEY'))


def _request(config):
    return {
        'model': config.model,
        'max_tokens': MAX_TOKENS,
        'system': SYSTEM,
        'tools': tools(),
        'output_config': {'effort': config.effort},
        'cache_control': {'type': 'ephemeral'},
        # A model that declines a request for policy reasons hands it to its default fallback model. On a model
        # with no fallback, the request runs as it is.
        'betas': ['server-side-fallback-2026-07-01'],
        'fallbacks': 'default',
    }


#: The API's answer when a thinking block is replayed into a conversation it was not made in: here, one whose
#: system prompt or tools have changed since (the site was updated between two messages of a chat).
STALE_THINKING = 'bound to a different conversation'
THINKING_BLOCKS = ('thinking', 'redacted_thinking')


def _create(api, chat, request):
    """Ask the model, with the chat so far. A chat whose earlier thinking was made under another system prompt or
    tool list (the site updated since) is sent once more without it: that thinking can't be replayed, and the rest of
    the conversation still stands."""
    try:
        return api.beta.messages.create(messages=chat.messages, **request)
    except anthropic.BadRequestError as error:
        if STALE_THINKING not in str(error) or not _drop_thinking(chat):
            raise
    return api.beta.messages.create(messages=chat.messages, **request)


def _drop_thinking(chat):
    """Take the thinking out of the chat's messages, keeping what was said and done. True if there was any."""
    dropped = False
    kept = []
    for message in chat.messages:
        content = message['content']
        if message['role'] == 'assistant' and isinstance(content, list):
            without = [block for block in content if block.get('type') not in THINKING_BLOCKS]
            if len(without) != len(content):
                dropped = True
                if not without:
                    # Nothing but thinking: nothing left to say, and the API takes no empty message.
                    continue
                message = {**message, 'content': without}
        kept.append(message)
    if dropped:
        chat.messages = kept
        chat.save(update_fields=['messages'])
    return dropped


def _show(chat, entry):
    chat.transcript.append(entry)
    chat.save(update_fields=['transcript', 'modified'])


def run_turn(chat_id, text, host, meta=None, api=None):
    """Answer ``text`` in chat ``chat_id``: ask the model, run the tools it calls, and so on until it is done.

    ``host`` and ``meta`` are the request's, for drawing the reports a plan builds. ``api`` is the client to use
    (tests give their own). Everything said and done goes into the chat as it happens, for the page to show."""
    chat = AssistantChat.objects.get(pk=chat_id)
    try:
        config = AssistantSettings.load()
        api = api or client(config)
        content = [{'type': 'text', 'text': note} for note in chat.notes] + [{'type': 'text', 'text': text}]
        chat.messages.append({'role': 'user', 'content': content})
        chat.notes = []
        if not chat.title:
            chat.title = text[:200]
        chat.save(update_fields=['messages', 'notes', 'title'])
        turn = Turn(chat, host, meta)
        request = _request(config)
        for _ in range(MAX_STEPS):
            response = _create(api, chat, request)
            content = [block.to_dict() for block in response.content]
            # A refused or empty reply isn't kept: the API takes no empty assistant message back, and a refusal
            # isn't a turn to build on.
            if content and response.stop_reason != 'refusal':
                chat.messages.append({'role': 'assistant', 'content': content})
                chat.save(update_fields=['messages'])
            said = '\n\n'.join(block.text for block in response.content if block.type == 'text').strip()
            if said:
                _show(chat, {'role': 'assistant', 'text': said})
            if response.stop_reason == 'pause_turn':
                continue
            if response.stop_reason != 'tool_use':
                if response.stop_reason == 'refusal':
                    _show(chat, {'role': 'error', 'text': 'The model declined to answer that.'})
                elif response.stop_reason == 'max_tokens':
                    _show(chat, {'role': 'error', 'text': 'The reply ran out of room before it finished.'})
                return
            results = []
            for block in response.content:
                if block.type != 'tool_use':
                    continue
                try:
                    result, shown = turn.call(block.name, block.input)
                    results.append({'type': 'tool_result', 'tool_use_id': block.id, 'content': json.dumps(result)})
                    if isinstance(shown, dict):
                        _show(chat, {'role': 'run', **shown})
                    else:
                        _show(chat, {'role': 'tool', 'text': shown})
                except ToolError as error:
                    results.append(
                        {'type': 'tool_result', 'tool_use_id': block.id, 'content': str(error), 'is_error': True}
                    )
                    _show(chat, {'role': 'tool', 'text': _failed(block.name, error), 'failed': True})
            chat.messages.append({'role': 'user', 'content': results})
            chat.save(update_fields=['messages'])
        _show(chat, {'role': 'error', 'text': f'Stopped after {MAX_STEPS} steps without finishing.'})
    except anthropic.APIError as error:
        _show(chat, {'role': 'error', 'text': _api_error(error)})
    except Exception:
        logger.exception('Report assistant chat %s failed', chat_id)
        _show(chat, {'role': 'error', 'text': 'Something went wrong. The details are in the server log.'})
    finally:
        _rewind_unanswered(chat)
        chat.running = False
        chat.save(update_fields=['running'])


def _failed(name, error):
    first = str(error).splitlines()[0]
    return f'{name}: {first}'


def _api_error(error):
    if isinstance(error, anthropic.AuthenticationError):
        return 'The API key was refused. Check it on the AI settings page.'
    if isinstance(error, anthropic.NotFoundError):
        return 'The API did not recognise the model. Choose another on the AI settings page.'
    if isinstance(error, anthropic.RateLimitError):
        return 'The API is rate limiting this key. Try again in a minute.'
    if isinstance(error, anthropic.APIStatusError):
        return f'The API answered {error.status_code}: {error.message}'
    if isinstance(error, anthropic.APIConnectionError):
        return 'Could not reach the API. Check the network.'
    return str(error)


def _rewind_unanswered(chat):
    """Drop a last assistant message whose tool calls have no results, so the next message starts cleanly."""
    last = chat.messages[-1] if chat.messages else {}
    if last.get('role') == 'assistant' and any(block.get('type') == 'tool_use' for block in last['content']):
        chat.messages.pop()
        chat.save(update_fields=['messages'])


def run_in_background(chat, text, host, meta):
    """Start :func:`run_turn` on a thread of its own; the page polls the chat for what it says and does."""

    def run():
        try:
            run_turn(chat.pk, text, host, meta)
        finally:
            with _live_lock:
                _live.discard(chat.pk)
            close_old_connections()

    with _live_lock:
        _live.add(chat.pk)
    threading.Thread(target=run, daemon=True).start()


def is_live(chat_id):
    with _live_lock:
        return chat_id in _live


def recover(chat):
    """A chat marked running whose thread has gone is let go, with a word on the page, so it can carry on."""
    if not chat.running or is_live(chat.pk):
        return chat
    if AssistantChat.objects.filter(pk=chat.pk, running=True).update(running=False):
        chat.refresh_from_db()
        _rewind_unanswered(chat)
        _show(chat, {'role': 'error', 'text': 'The answer was cut off (the server restarted). Send it again.'})
    return chat


# --- Undo --------------------------------------------------------------------------------------------
def undo_run(chat, number):
    """Undo plan ``number`` of ``chat``: what it built discarded, what it changed put back. Returns a message
    for the person; the model hears of it with their next message."""
    run = next((run for run in chat.runs if run['number'] == number), None)
    if run is None or run['undone']:
        return 'That has already been undone.'
    try:
        with transaction.atomic():
            query_ids = builder.undo(
                run['report_ids'],
                run['snapshots'],
                created_dashboard_id=run['created_dashboard_id'],
                built_fingerprints=run['fingerprints'],
                dashboard_id=run['dashboard_id'],
                layout_changes=run['layout_changes'],
            )
    except existing.UndoConflict as error:
        return str(error)
    for other in chat.runs:
        other['layout_changes'] = builder.remap_queries(other['layout_changes'], query_ids)
    run['undone'] = True
    names = ', '.join(link['name'] for link in run['links'])
    chat.notes.append(f'(The person undid plan {number}: {names}. It is as it was before that plan.)')
    chat.transcript.append({'role': 'tool', 'text': f'Undid plan {number}'})
    chat.save(update_fields=['runs', 'notes', 'transcript'])
    return None
