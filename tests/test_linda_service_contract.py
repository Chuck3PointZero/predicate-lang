# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Focused behavior checks for the space service contract."""
import asyncio
from copy import deepcopy
from pathlib import Path
import shutil

import pytest

from linda.limits import Limits
from linda.server import SPACE_PROJECT, Spaces, deliver, load_space_program
from linda.service import CommandResult, Outcome, SpaceService
from linda.wire import to_fields
from predicate.runtime.engine import PredRuntimeError


def test_shared_submission_cancel_inspection_recovery_and_shutdown_contract():
    async def body():
        spaces = Spaces(load_space_program(), limits=Limits(space={'tuples': 1}))
        service = spaces.service('test')
        assert isinstance(service, SpaceService)
        assert spaces.service('test') is service
        sent = []
        async def send(payload): sent.append(payload)
        async def submit(rid, op, values, client='alice:c', **options):
            fields, args = to_fields(values)
            result = await service.submit(client, rid, op=op, fields=fields, args=args, send=send, **options)
            assert isinstance(result, CommandResult)
            return result
        try:
            assert (await submit('claim', 'claim', ['reserved'])).outcome == Outcome.COMPLETE
            assert (await submit('saved', 'out', ['saved'])).outcome == Outcome.COMPLETE
            view = service.inspect()
            assert view.tuples == [['saved']] and not view.failure
            assert (await submit('full', 'out', ['another'])).outcome == Outcome.REJECTED
            assert not spaces.quotas.pending
            pending = await submit('wait', 'rd', ['later'])
            assert pending.outcome == Outcome.PENDING and not pending.deliveries
            assert service.owns_route('alice:c', 'wait', send)
            async def replacement(payload): raise AssertionError('replacement must not own wait')
            duplicate = await service.submit('alice:c', 'wait', op='rd', fields=[('str', 'later')], send=replacement)
            assert duplicate.outcome == Outcome.REJECTED
            assert service.owns_route('alice:c', 'wait', send)
            assert (await service.cancel('alice:c', 'wait')).outcome == Outcome.COMPLETE
            assert not service.pending('alice:c', 'wait') and not service.inspect().waiting
            assert (await submit('sub', 'event', ['topic'], lease=600000, existing=False)).outcome == Outcome.COMPLETE
            assert (await service.tick()).outcome == Outcome.COMPLETE
            committed = deepcopy(service.inspect().records['Tuple'])
            # Fault injection stays inside the backend; callers inspect/reconcile via the service.
            spaces.get('test')._fault(PredRuntimeError('test reconciliation required'))
            assert (await submit('faulted', 'rdp', ['saved'])).outcome == Outcome.FAULTED
            assert service.inspect().failure
            with pytest.raises(Exception):
                await service.recover([{'invalid': True}])
            assert service.inspect().failure and service.inspect().tuples == [['saved']]
            await service.recover(committed)
            assert not service.inspect().failure and service.inspect().tuples == [['saved']]
            assert service.inspect().records['Writer'] and service.inspect().subscriptions
            # Ownership survives explicit recovery (free tuple capacity first).
            assert (await submit('take', 'in', ['saved'])).outcome == Outcome.COMPLETE
            assert (await submit('forbidden', 'out', ['reserved'], client='bob:c')).outcome == Outcome.REJECTED
            assert (await submit('last', 'rd', ['later'])).outcome == Outcome.PENDING
            sent.clear()
            closed = await service.close()
            assert service.retiring and not sent  # delivery belongs to the caller
            assert len(closed.deliveries) == 1 and closed.outcome == Outcome.FAULTED
            await deliver(closed.deliveries)
            assert len(sent) == 1 and sent[0]['id'] == 'last'
            assert not service.pending('alice:c', 'last')
            assert not (await service.close()).deliveries
        finally:
            await spaces.aclose()
    asyncio.run(body())


def test_service_incomplete_native_run_is_faulted_not_complete(tmp_path):
    project = tmp_path / 'space'
    shutil.copytree(SPACE_PROJECT, project, ignore=shutil.ignore_patterns('.predicate'))
    config = project / 'predicate.toml'
    text = config.read_text()
    # Existing Linda project has an explicit engine budget; make one ordinary out incomplete.
    import re
    text, changed = re.subn(r'budget\s*=\s*\d+', 'budget = 1', text)
    assert changed == 1
    config.write_text(text)
    async def body():
        spaces = Spaces(load_space_program(str(project)))
        service = spaces.service('test')
        try:
            async def send(payload): pass
            result = await service.submit('alice:c', 'limited', op='out', fields=[('str', 'ordinary')], send=send)
            assert result.outcome == Outcome.FAULTED and result.failure
            assert len(result.deliveries) == 1 and result.deliveries[0][1]['status'].startswith('error:')
            assert service.inspect().failure and not service.pending('alice:c', 'limited')
        finally:
            await spaces.aclose()
    asyncio.run(body())


def test_service_recovery_keeps_audit_identity_and_shutdown_is_not_a_fault_event():
    from linda.audit import SecurityAudit
    async def body():
        events = []
        spaces = Spaces(load_space_program(), audit=SecurityAudit(events.append))
        service = spaces.service('test')
        try:
            spaces.get('test')._fault(PredRuntimeError('test reconciliation required'))
            await service.recover([], actor='operator', correlation='a' * 32)
            recovery = [event for event in events if event['event'] == 'administrative_recovery']
            assert [event['reason'] for event in recovery] == ['requested', 'completed']
            assert all(event['actor'] == 'operator' and event['correlation'] == 'a' * 32 for event in recovery)
            events.clear()
            await service.close()
            assert not [event for event in events if event['event'] == 'space_fault']
        finally:
            await spaces.aclose()
    asyncio.run(body())
