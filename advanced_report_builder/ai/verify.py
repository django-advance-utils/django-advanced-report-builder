"""Proves a newly built report works by rendering it, not by the fact that it saved.

A bad column or filter saves without complaint and only fails when the report is drawn -- and a
table's rows are fetched by a second request after the page loads, so a page that renders can
still have a table that doesn't. Each report is requested exactly as a browser would request it:
through the whole middleware stack, as the person who asked, at the URL the host draws a report
at; a table then has its rows fetched the way its datatable fetches them.

The requests run in-process on the caller's database connection, so they see reports that are
not committed yet -- the check runs inside the transaction that made them, and a failure rolls the
lot back.
"""

import contextlib
import contextvars
import html
import json
import re
import threading
import time
from importlib import import_module
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY
from django.core.handlers.base import BaseHandler
from django.core.signals import got_request_exception
from django.db import DatabaseError, connection, transaction
from django.test import RequestFactory

from advanced_report_builder.ai import kinds
from advanced_report_builder.ai.host import get_host

try:
    import sentry_sdk
except ImportError:  # Sentry is optional: without it there is nothing to keep quiet.
    sentry_sdk = None

#: The report builder draws a report it cannot build as this alert instead (its error.html), still
#: as a 200.
#: Matched on meaning rather than exact bytes, so reordered attributes or compact JSON still match;
#: the render tests in test_report_assistant.py draw real broken reports and fail if either stops
#: matching what the report builder produces.
ERROR_POD_MARK = re.compile(rb'<div[^>]*\balert-warning\b[^>]*role="alert"|<div[^>]*role="alert"[^>]*\balert-warning\b')
#: A tile or chart whose query fails does not error at all: the report builder draws it from a
#: single "N/A" cell, still as a 200. A count that finds nothing is 0, never this.
FAILED_DATA_MARK = re.compile(rb'"data"\s*:\s*\[\s*\[\s*"N/A"\s*\]\s*\]')


def error_pod_reason(content, mark):
    """The message an error pod shows, after its ``mark``: the report builder names what it refused there, such as a
    field the report's type does not offer."""
    start = content.find(b'>', mark.end() - 1) + 1
    end = content.find(b'</div>', start)
    if start <= 0 or end < 0:
        return ''
    text = re.sub(r'<[^>]+>', ' ', content[start:end].decode(errors='replace'))
    return ' '.join(html.unescape(text).split())[:300]


#: What identifies where a request came from. A project may honour a session only from the address it
#: was granted to, so the check carries the person's own.
CLIENT_META = ('REMOTE_ADDR', 'HTTP_X_FORWARDED_FOR', 'HTTP_X_REAL_IP')


def client_meta(request):
    """The parts of ``request`` that say where it came from, for :func:`check_reports`."""
    return {key: request.META[key] for key in CLIENT_META if key in request.META}


class CannotCheck(Exception):
    """The reports could not be drawn at all, for a reason no change to the plan would fix -- the
    host is another tenant's, or the person could not be signed in to draw them. Ends the run."""


class WrongTenant(CannotCheck):
    pass


#: True while ReportRenderer._send has a request of its own in Django's handler.
_drawing = contextvars.ContextVar('report_assistant_drawing', default=False)


def _not_the_draws_own_500(event, hint):
    """Sentry event processor for a report drawn here: drops what Django's handler reports of a draw that raised.

    A report that raises while it is drawn is what this module looks for -- ``_caught`` takes the exception
    and it comes back as one of the problems, the plan is put right, and nothing is saved -- so it is a finding
    here, not a fault. sentry-sdk's Django integration reports it all the same, from Django's
    ``got_request_exception``, as an unhandled 500: an issue for every broken draft the assistant ever
    checked. Only that report goes; anything else a
    draw sends -- an error some code logs, a ``capture_exception`` of its own -- still reaches Sentry.

    A global processor, switched on by ``_drawing``, rather than one added to a scope for the draw: the
    Django integration adds a processor of its own to the current scope for every request, and a scope
    past 20 of them clears its whole list (``Scope.add_event_processor``) -- this one with them. Where
    nothing gives each request a scope of its own, as in a unit-test process, they pile up, and on the
    runners the draw's processor was cleared often enough for 5V and 5T to go on arriving after it was
    added. Nothing clears the global list.

    Only when sentry-sdk is installed.
    """
    if not _drawing.get():
        return event
    for value in (event.get('exception') or {}).get('values') or ():
        if (value.get('mechanism') or {}).get('type') == 'django':
            return None
    return event


# Once, as the module is imported: the list is the process's, and outlives every client.
if sentry_sdk is not None:
    sentry_sdk.scope.add_global_event_processor(_not_the_draws_own_500)


def _own_scope():
    """A Sentry scope of its own for one draw, or nothing to enter without Sentry."""
    return sentry_sdk.new_scope() if sentry_sdk is not None else contextlib.nullcontext()


def _looks_failed(response):
    content = getattr(response, 'content', b'')
    return bool(ERROR_POD_MARK.search(content) or FAILED_DATA_MARK.search(content))


class ReportRenderer:
    def __init__(self, user, host, meta=None):
        self.host = host
        self.assistant_host = get_host()
        # With django-tenants, the tenant the reports are on: a host that is another's would move the connection.
        self.tenant = getattr(connection, 'tenant', None)
        self.schema_name = getattr(connection, 'schema_name', None)
        self.handler = BaseHandler()
        self.handler.load_middleware()
        # The project's own session engine: a session in another store would not be the one the page reads.
        self.session = import_module(settings.SESSION_ENGINE).SessionStore()
        self.session[SESSION_KEY] = str(user.pk)
        self.session[BACKEND_SESSION_KEY] = settings.AUTHENTICATION_BACKENDS[0]
        self.session[HASH_SESSION_KEY] = user.get_session_auth_hash()
        self.session.save()
        self.factory = RequestFactory(
            HTTP_HOST=host,
            HTTP_USER_AGENT=self.assistant_host.user_agent,
            HTTP_COOKIE=f'{settings.SESSION_COOKIE_NAME}={self.session.session_key}',
            **(meta or {}),
        )

    def close(self):
        self.session.delete()

    def _send(self, request):
        request._dont_enforce_csrf_checks = True
        self.last_error = None
        # Each request in a savepoint of its own: a database error while drawing -- even one the
        # report builder catches and draws as "N/A" -- leaves the transaction aborted, and every
        # later check would fail on that instead of on its own merits.
        savepoint = transaction.savepoint() if connection.in_atomic_block else None
        # A scope of its own keeps the processor the Django integration adds for the request off the caller's.
        drawing = _drawing.set(True)
        try:
            with _own_scope():
                response = self.handler.get_response(request)
        finally:
            _drawing.reset(drawing)
        # The tenant middleware sets the connection to the host's tenant. A host that is not this
        # tenant's would leave everything after this -- the next build included -- in another schema.
        wrong_tenant = getattr(connection, 'schema_name', None) != self.schema_name
        if wrong_tenant:
            connection.set_tenant(self.tenant)
        if savepoint is not None:
            failed = wrong_tenant or response.status_code >= 500 or self.last_error or _looks_failed(response)
            if failed:
                transaction.savepoint_rollback(savepoint)
            else:
                try:
                    transaction.savepoint_commit(savepoint)
                except DatabaseError:
                    transaction.savepoint_rollback(savepoint)
        if wrong_tenant:
            raise WrongTenant(f"{self.host} is not this tenant's host, so nothing could be checked.")
        # Deliberately not response.close(): that fires request_finished, which closes the
        # database connection -- and with it the open transaction the new reports are in.
        return response

    def _caught(self, sender, request=None, **kwargs):
        """The exception behind a 500, which the response itself no longer carries."""
        import sys

        error = sys.exc_info()[1]
        if error is not None:
            self.last_error = f'{type(error).__name__}: {str(error)[:300]}'

    def _failed(self, report, what, response):
        reason = f' ({self.last_error})' if self.last_error else ''
        return [f'{report.name}: {what} answered {response.status_code}{reason}.']

    def problems(self, report):
        """What is wrong with ``report`` when drawn, or [] when it draws -- every saved query of it,
        since a tile report shows each of its queries as a tile of its own."""
        found = self._problems(report, self.assistant_host.report_url(report))
        for query in report.reportquery_set.order_by('order', 'pk')[1:]:
            # The report page draws another of its queries when the slug names it, as its own
            # Version menu does.
            found += self._problems(report, self.assistant_host.report_url(report, query), query.name)
        return found

    def _problems(self, report, url, query_name=None):
        label = f'{report.name} ({query_name})' if query_name else report.name
        report = _Labelled(report, label)
        try:
            response = self._send(self.factory.get(url))
            if response.status_code in self.assistant_host.refused_statuses:
                raise CannotCheck(
                    'The reports could not be drawn as you (the page sent us to sign in, or refused). '
                    'Sign in again and ask again.'
                )
            if response.status_code != 200:
                return self._failed(report, 'the page', response)
            if mark := ERROR_POD_MARK.search(response.content):
                reason = error_pod_reason(response.content, mark)
                return [f'{report.name}: the report builder could not draw it' + (f' ({reason}).' if reason else '.')]
            if FAILED_DATA_MARK.search(response.content):
                return [f'{report.name}: the report builder could not count it -- check its filters.']
            kind = kinds.for_instance_type(report.instance_type)
            if kind is not None and (found := kind.page_problems(report, response.content)):
                return found
            if kind is not None and kind.fetches_rows:
                response = self._send(
                    # Form-encoded, as the datatable's own jQuery request is: the ajax layer routes a
                    # multipart post elsewhere.
                    self.factory.post(
                        url,
                        urlencode({'datatable_data': 'true', 'table_id': f'table_{report.pk}'}),
                        content_type='application/x-www-form-urlencoded',
                        HTTP_X_REQUESTED_WITH='XMLHttpRequest',
                    )
                )
                if response.status_code != 200:
                    return self._failed(report, 'fetching its rows', response)
                rows = json.loads(response.content)
                # A field the rows cannot be fetched by is answered as an error DataTables shows, not a 500.
                if 'error' in rows:
                    return [f'{report.name}: fetching its rows: {rows["error"]}']
                rows['data']
        except CannotCheck:
            raise
        except Exception as error:  # noqa: BLE001 -- any failure to draw is the finding
            return [f'{report.name}: {type(error).__name__}: {error}']
        return []


class _Labelled:
    """A report under the name a problem should give it."""

    def __init__(self, report, name):
        self.name, self.pk, self.slug, self.instance_type = name, report.pk, report.slug, report.instance_type


_NOTHING = object()


#: The longest the whole check may take. It runs inside the build's transaction, where no heartbeat
#: can be seen, so it has to finish well inside the stalled-worker rule (tasks.STALLED_AFTER).
CHECK_LIMIT_SECONDS = 8 * 60


def check_reports(reports, *, user, host, meta=None, on_each=None, limit_seconds=CHECK_LIMIT_SECONDS):
    """Every problem drawing ``reports``, or []. ``on_each`` hears the name of each report as it is
    drawn -- the request's heartbeat while a long check runs."""
    renderer = ReportRenderer(user, host, meta)
    got_request_exception.connect(renderer._caught)
    # A middleware may leave the request it saw on the thread for later code to read. In a worker that
    # thread outlives this run, so whatever was there before is put back.
    thread = threading.current_thread()
    before = getattr(thread, 'request', _NOTHING)
    try:
        found = []
        deadline = time.monotonic() + limit_seconds
        for report in reports:
            if time.monotonic() > deadline:
                found.append(
                    f'Drawing these reports took longer than {limit_seconds // 60} minutes. Make them lighter: '
                    'fewer reports, or tables that match fewer rows.'
                )
                break
            if on_each:
                on_each(f'   drawing {report.name}')
            found += renderer.problems(report)
        return found
    finally:
        got_request_exception.disconnect(renderer._caught)
        if before is _NOTHING:
            thread.__dict__.pop('request', None)
        else:
            thread.request = before
        renderer.close()
