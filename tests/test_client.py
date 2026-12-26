import json
import sys
from unittest.mock import Mock

import pytest
import requests

from scripts import client

JOB_ID = 'a' * 64


@pytest.fixture
def entry(monkeypatch):
    credential = Mock()
    credential.return_value.get_token.return_value.token = 'local-test-token'
    http = Mock()
    monkeypatch.setattr(client, 'AzureCliCredential', credential)
    monkeypatch.setattr(client.requests, 'request', http)

    def invoke(*args):
        monkeypatch.setattr(sys, 'argv', ['client.py', '--url', 'https://example.test', '--scope', 'api://test/.default', *args])
        return client.main()

    return invoke, http


@pytest.mark.parametrize('error', [requests.ReadTimeout, requests.ConnectionError])
@pytest.mark.parametrize('supplied_key', [True, False])
def test_submission_transport_failure_preserves_recovery_key(entry, tmp_path, capsys, monkeypatch, error, supplied_key):
    invoke, http = entry
    payload = tmp_path / 'job.json'
    payload.write_text(json.dumps({'jar': 'test'}))
    key = 'stable-key-123'
    monkeypatch.setattr(client.uuid, 'uuid4', lambda: Mock(hex=key))
    http.side_effect = error('private transport detail')
    args = ['submit', str(payload)] + (['--key', key] if supplied_key else [])
    with pytest.raises(SystemExit) as exc:
        invoke(*args)
    assert exc.value.code == 1
    http.assert_called_once()
    assert http.call_args.kwargs['headers']['Idempotency-Key'] == key
    captured = capsys.readouterr()
    assert key in captured.out and key in captured.err
    assert 'unknown' in captured.err.lower()
    assert 'same' in captured.err.lower() and '--key' in captured.err
    assert 'private transport detail' not in captured.err


def test_cancel_transport_failure_directs_to_status(entry, capsys):
    invoke, http = entry
    http.side_effect = requests.ReadTimeout('private transport detail')
    with pytest.raises(SystemExit) as exc:
        invoke('cancel', JOB_ID)
    assert exc.value.code == 1
    http.assert_called_once()
    captured = capsys.readouterr()
    assert 'unknown' in captured.err.lower()
    assert 'status' in captured.err.lower() and JOB_ID in captured.err
    assert 'private transport detail' not in captured.err


def test_read_transport_failure_is_not_reported_as_unknown_mutation(entry, capsys):
    invoke, http = entry
    http.side_effect = requests.ConnectionError('private transport detail')
    with pytest.raises(SystemExit) as exc:
        invoke('status', JOB_ID)
    assert exc.value.code == 1
    http.assert_called_once()
    captured = capsys.readouterr()
    assert 'retry' in captured.err.lower()
    assert 'unknown' not in captured.err.lower()
    assert 'private transport detail' not in captured.err


def test_http_status_and_output_preserved(entry, capsys):
    invoke, http = entry
    http.return_value = Mock(status_code=200, text='{"status":"QUEUED"}')
    invoke('status', JOB_ID)
    assert capsys.readouterr().out == '200 {"status":"QUEUED"}\n'
    http.return_value = Mock(status_code=409, text='{"code":"IDEMPOTENCY_CONFLICT"}')
    with pytest.raises(SystemExit) as exc:
        invoke('status', JOB_ID)
    assert exc.value.code == 1
    assert capsys.readouterr().out == '409 {"code":"IDEMPOTENCY_CONFLICT"}\n'


def test_server_error_after_submit_preserves_response_and_key(entry, tmp_path, capsys):
    invoke, http = entry
    payload = tmp_path / 'job.json'
    payload.write_text('{}')
    http.return_value = Mock(status_code=503, text='{"code":"SERVICE_UNAVAILABLE"}')
    with pytest.raises(SystemExit) as exc:
        invoke('submit', str(payload), '--key', 'stable-key-123')
    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert '503 {"code":"SERVICE_UNAVAILABLE"}' in captured.out
    assert 'unknown' in captured.err.lower() and '--key stable-key-123' in captured.err
    http.assert_called_once()
