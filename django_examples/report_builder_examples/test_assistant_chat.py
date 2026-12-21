"""The example's report assistant chat: the tool loop, undo and the pages, with a scripted stand-in for the API.

The stand-in hands back what a model would -- tool calls, then text -- so everything from there runs for real:
the lookups, checking, building and drawing a plan, and undoing it.
"""

import json
from unittest import mock

import anthropic
import httpx2
from django.test import override_settings

from advanced_report_builder.models import Dashboard, Report, TableReport
from report_builder_examples import assistant
from report_builder_examples.models import AssistantChat, AssistantSettings, UserProfile
from report_builder_examples.test_report_assistant import AssistantTestBase, table


class Block:
    def __init__(self, type, **fields):
        self.type = type
        self.__dict__.update(fields)
        self._fields = {'type': type, **fields}

    def to_dict(self):
        return dict(self._fields)


def says(text):
    return mock.Mock(content=[Block('text', text=text)], stop_reason='end_turn')


def calls(*tool_calls):
    blocks = [Block('tool_use', id=f'call{n}', name=name, input=inputs) for n, (name, inputs) in enumerate(tool_calls)]
    return mock.Mock(content=blocks, stop_reason='tool_use')


class ScriptedApi:
    """Answers each request with the next of ``replies``, and keeps the requests."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []
        self.beta = mock.Mock()
        self.beta.messages.create.side_effect = self.create

    def create(self, **request):
        self.requests.append(json.loads(json.dumps(request)))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


@override_settings(ALLOWED_HOSTS=['testserver'])
class ChatTests(AssistantTestBase):
    def setUp(self):
        super().setUp()
        self.chat = AssistantChat.objects.create(user=self.user)

    def turn(self, text, *replies):
        api = ScriptedApi(*replies)
        assistant.run_turn(self.chat.pk, text, 'testserver', api=api)
        self.chat.refresh_from_db()
        return api

    def tool_results(self, api, request=-1):
        return api.requests[request]['messages'][-1]['content']

    def test_a_turn_looks_things_up_builds_the_plan_and_answers(self):
        plan = {'dashboard_name': 'Chat dashboard', 'reports': [table('Chat companies')]}
        api = self.turn(
            'A table of companies',
            calls(('list_report_types', {}), ('search_report_type', {'report_type': 'company', 'text': 'name'})),
            calls(('submit_plan', plan)),
            says('I built a table of companies.'),
        )
        report = Report.objects.get(name='Chat companies')
        self.assertTrue(TableReport.objects.filter(pk=report.pk).exists())
        # Both lookups answered in one message, in order.
        first = self.tool_results(api, 1)
        self.assertEqual([result['tool_use_id'] for result in first], ['call0', 'call1'])
        self.assertIn('company', first[0]['content'])
        self.assertIn('columns', json.loads(first[1]['content']))
        built = json.loads(self.tool_results(api, 2)[0]['content'])
        self.assertEqual(built, {'built': ['Chat companies'], 'changed': [], 'dashboard': 'Chat dashboard'})
        roles = [entry['role'] for entry in self.chat.transcript]
        self.assertEqual(roles, ['tool', 'tool', 'run', 'assistant'])
        run = self.chat.transcript[2]
        self.assertEqual([link['what'] for link in run['links']], ['built', 'dashboard'])
        self.assertEqual(self.chat.runs[0]['report_ids'], [report.pk])
        self.assertEqual(self.chat.title, 'A table of companies')
        self.assertFalse(self.chat.running)
        # The conversation as the API takes it back: user, assistant, user (results), ... ending on the answer.
        self.assertEqual([m['role'] for m in self.chat.messages], ['user', 'assistant'] * 3)

    def test_the_request_names_the_model_effort_and_tools(self):
        AssistantSettings.objects.create(api_key='sk-test', model='claude-sonnet-5-5', effort='medium')
        api = self.turn('Hello', says('Hello.'))
        request = api.requests[0]
        self.assertEqual(request['model'], 'claude-sonnet-5-5')
        self.assertEqual(request['output_config'], {'effort': 'medium'})
        self.assertEqual(request['fallbacks'], 'default')
        names = [tool['name'] for tool in request['tools']]
        self.assertEqual(names[-1], 'submit_plan')
        self.assertIn('reports', request['tools'][-1]['input_schema']['properties'])

    def test_a_plan_with_problems_goes_back_and_builds_nothing(self):
        bad = {'reports': [table('Broken', columns=['no_such_column'])]}
        api = self.turn('Build it', calls(('submit_plan', bad)), says('Sorry.'))
        result = self.tool_results(api, 1)[0]
        self.assertTrue(result['is_error'])
        self.assertIn('no_such_column', result['content'])
        self.assertFalse(Report.objects.filter(name='Broken').exists())
        self.assertTrue(self.chat.transcript[0]['failed'])
        self.assertEqual(self.chat.runs, [])

    def test_a_lookup_that_fails_goes_back_as_an_error(self):
        api = self.turn('x', calls(('search_report_type', {'report_type': 'nope', 'text': ''})), says('Hm.'))
        result = self.tool_results(api, 1)[0]
        self.assertTrue(result['is_error'])
        self.assertIn('There is no report type "nope"', result['content'])

    def test_count_rows_and_list_values_take_filters(self):
        api = self.turn(
            'How many?',
            calls(
                ('count_rows', {'report_type': 'company', 'filters': [{'filter_id': 'active', 'operator': 'equal',
                                                                       'value': True}]}),
                ('count_rows', {'report_type': 'company'}),
            ),
            says('Three.'),
        )  # fmt: skip
        results = [json.loads(result['content']) for result in self.tool_results(api, 1)]
        self.assertEqual(results, [{'rows': 3}, {'rows': 4}])

    def test_undo_puts_it_back_and_the_model_hears_of_it(self):
        plan = {'dashboard_name': 'Undo dashboard', 'reports': [table('Undo me')]}
        self.turn('Build', calls(('submit_plan', plan)), says('Built.'))
        self.assertIsNone(assistant.undo_run(self.chat, 1))
        self.assertFalse(Report.objects.filter(name='Undo me').exists())
        self.assertFalse(Dashboard.objects.filter(name='Undo dashboard').exists())
        self.assertEqual(assistant.undo_run(self.chat, 1), 'That has already been undone.')
        api = self.turn('And now?', says('OK.'))
        sent = api.requests[0]['messages'][-1]['content']
        self.assertIn('undid plan 1: Undo me', sent[0]['text'])
        self.assertEqual(sent[1]['text'], 'And now?')
        self.chat.refresh_from_db()
        self.assertEqual(self.chat.notes, [])

    def test_undo_refuses_once_someone_has_changed_what_was_built(self):
        self.turn('Build', calls(('submit_plan', {'reports': [table('Mine now')]})), says('Built.'))
        Report.objects.filter(name='Mine now').update(name='Renamed by hand')
        self.assertIn('has been changed', assistant.undo_run(self.chat, 1))
        self.assertTrue(Report.objects.filter(name='Renamed by hand').exists())

    def test_an_api_error_is_shown_and_the_chat_can_go_on(self):
        refused = anthropic.AuthenticationError(
            'bad key', response=httpx2.Response(401, request=httpx2.Request('POST', 'https://x')), body=None
        )
        self.turn('Hello', refused)
        self.assertEqual(self.chat.transcript[-1]['role'], 'error')
        self.assertIn('API key was refused', self.chat.transcript[-1]['text'])
        self.assertFalse(self.chat.running)
        # A tool call left without results is dropped, so the next message starts cleanly.
        with self.assertLogs('report_builder_examples.assistant', 'ERROR'):
            self.turn('Hello', calls(('list_targets', {})), RuntimeError('boom'))
        self.assertEqual(self.chat.messages[-1]['role'], 'user')
        self.assertIn('server log', self.chat.transcript[-1]['text'])

    def test_thinking_from_before_the_site_changed_is_dropped_and_the_chat_goes_on(self):
        # A chat from before an update: its thinking was made under other tools, which the API won't take back.
        self.chat.messages = [
            {'role': 'user', 'content': [{'type': 'text', 'text': 'Hello'}]},
            {
                'role': 'assistant',
                'content': [{'type': 'thinking', 'thinking': '', 'signature': 'x'}, {'type': 'text', 'text': 'Hi'}],
            },
            {'role': 'user', 'content': [{'type': 'text', 'text': 'And?'}]},
            {'role': 'assistant', 'content': [{'type': 'redacted_thinking', 'data': 'x'}]},
        ]
        self.chat.save()
        stale = anthropic.BadRequestError(
            'messages.1.content.0: Invalid `signature` in `thinking` block. The block is bound to a different '
            'conversation. The `tools` list differs from the one this block was created with.',
            response=httpx2.Response(400, request=httpx2.Request('POST', 'https://x')),
            body=None,
        )
        api = self.turn('Make it red', stale, says('Done.'))
        sent = api.requests[-1]['messages']
        self.assertEqual(
            [block['type'] for message in sent for block in message['content']], ['text', 'text', 'text', 'text']
        )
        self.assertEqual(self.chat.transcript[-1], {'role': 'assistant', 'text': 'Done.'})
        # Any other bad request is shown, not retried.
        other = anthropic.BadRequestError(
            'messages: bad', response=httpx2.Response(400, request=httpx2.Request('POST', 'https://x')), body=None
        )
        api = self.turn('Again', other)
        self.assertEqual(len(api.requests), 1)
        self.assertEqual(self.chat.transcript[-1]['role'], 'error')

    def test_a_refusal_leaves_nothing_the_next_message_would_trip_on(self):
        refused = mock.Mock(content=[], stop_reason='refusal')
        self.turn('Hello', refused)
        self.assertEqual(self.chat.transcript[-1]['text'], 'The model declined to answer that.')
        api = self.turn('Something else', says('OK.'))
        self.assertTrue(all(message['content'] for message in api.requests[0]['messages']))

    def test_anything_a_tool_raises_goes_back_to_the_model(self):
        with (
            mock.patch.object(assistant.catalogue, 'targets', side_effect=RuntimeError('database gone')),
            self.assertLogs('report_builder_examples.assistant', 'ERROR'),
        ):
            api = self.turn('x', calls(('list_targets', {}), ('count_rows', {})), says('Hm.'))
        first, second = self.tool_results(api, 1)
        self.assertTrue(first['is_error'])
        self.assertIn('RuntimeError: database gone', first['content'])
        self.assertEqual(second['content'], 'count_rows needs report_type.')
        self.assertEqual(self.chat.transcript[-1], {'role': 'assistant', 'text': 'Hm.'})

    def test_filters_given_as_text_are_read_and_anything_else_refused(self):
        active = json.dumps([{'filter_id': 'active', 'operator': 'equal', 'value': True}])
        api = self.turn(
            'x',
            calls(('count_rows', {'report_type': 'company', 'filters': active}),
                  ('count_rows', {'report_type': 'company', 'filters': ['active']})),
            says('Hm.'),
        )  # fmt: skip
        first, second = self.tool_results(api, 1)
        self.assertEqual(json.loads(first['content']), {'rows': 3})
        self.assertIn('filters must be a list of filter objects', second['content'])

    def test_a_chat_whose_thread_died_is_let_go(self):
        AssistantChat.objects.filter(pk=self.chat.pk).update(running=True)
        self.chat.refresh_from_db()
        chat = assistant.recover(self.chat)
        self.assertFalse(chat.running)
        self.assertIn('cut off', chat.transcript[-1]['text'])
        # One that is still running on a thread is left alone.
        AssistantChat.objects.filter(pk=self.chat.pk).update(running=True)
        with mock.patch.object(assistant, 'is_live', return_value=True):
            self.assertTrue(assistant.recover(AssistantChat.objects.get(pk=self.chat.pk)).running)


@override_settings(ALLOWED_HOSTS=['testserver'])
class PageTests(AssistantTestBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def test_the_settings_page_saves_the_key_and_never_shows_it(self):
        with mock.patch.object(assistant, 'client') as client:
            response = self.client.post(
                '/assistant/settings/', {'api_key': 'sk-ant-secret-1234', 'model': 'claude-opus-5-5', 'effort': 'high'}
            )
        self.assertEqual(response.status_code, 302)
        client.return_value.models.retrieve.assert_called_once_with('claude-opus-5-5')
        self.assertEqual(AssistantSettings.load().api_key, 'sk-ant-secret-1234')
        page = self.client.get('/assistant/settings/').content.decode()
        self.assertNotIn('sk-ant-secret', page)
        self.assertIn('…1234', page)
        # Saved again with the key left empty: the key is kept.
        with mock.patch.object(assistant, 'client'):
            self.client.post('/assistant/settings/', {'api_key': '', 'model': 'claude-haiku-5-5', 'effort': 'low'})
        self.assertEqual(AssistantSettings.load().api_key, 'sk-ant-secret-1234')
        self.assertEqual(AssistantSettings.load().model, 'claude-haiku-5-5')

    def test_a_key_the_api_refuses_is_not_saved(self):
        refused = anthropic.AuthenticationError(
            'bad key', response=httpx2.Response(401, request=httpx2.Request('GET', 'https://x')), body=None
        )
        with mock.patch.object(assistant, 'client') as client:
            client.return_value.models.retrieve.side_effect = refused
            response = self.client.post(
                '/assistant/settings/', {'api_key': 'sk-wrong', 'model': 'claude-opus-5-5', 'effort': 'high'}
            )
        self.assertContains(response, 'The API refused that key.')
        self.assertEqual(AssistantSettings.objects.count(), 0)

    def test_only_staff_see_the_settings(self):
        plain = UserProfile.objects.create_user('plain', 'plain@example.com', 'secret')
        self.client.force_login(plain)
        self.assertEqual(self.client.get('/assistant/settings/').status_code, 404)
        self.assertEqual(self.client.get('/assistant/').status_code, 200)

    @mock.patch.dict('os.environ', {'ANTHROPIC_API_KEY': ''})
    def test_sending_needs_a_key(self):
        response = self.client.post('/assistant/send/', {'text': 'Hello'})
        self.assertEqual(response.status_code, 400)
        self.assertIn('API key', response.json()['error'])

    def test_sending_starts_a_turn_and_the_page_polls_it(self):
        AssistantSettings.objects.create(api_key='sk-test')
        # The turn's thread stands in as running throughout.
        with (
            mock.patch.object(assistant, 'run_in_background') as start,
            mock.patch.object(assistant, 'is_live', return_value=True),
        ):
            response = self.client.post('/assistant/send/', {'text': 'Hello'})
            chat = AssistantChat.objects.get(pk=response.json()['chat_id'])
            self.assertTrue(chat.running)
            # A second message while the first is answered is turned away.
            again = self.client.post('/assistant/send/', {'text': 'Again', 'chat_id': chat.pk})
            state = self.client.get(f'/assistant/{chat.pk}/').json()
        self.assertEqual(again.status_code, 409)
        start.assert_called_once()
        self.assertEqual(state['transcript'], [{'role': 'user', 'text': 'Hello'}])
        other = UserProfile.objects.create_user('other', 'other@example.com', 'secret')
        self.client.force_login(other)
        self.assertEqual(self.client.get(f'/assistant/{chat.pk}/').status_code, 404)

    def test_a_running_chat_is_not_deleted(self):
        chat = AssistantChat.objects.create(user=self.user, running=True)
        with mock.patch.object(assistant, 'is_live', return_value=True):
            self.client.post(f'/assistant/{chat.pk}/delete/')
        self.assertTrue(AssistantChat.objects.filter(pk=chat.pk).exists())

    def test_a_chat_id_that_is_not_a_number_is_no_chat(self):
        self.assertEqual(self.client.get('/assistant/?chat=abc').status_code, 200)
