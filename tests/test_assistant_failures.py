import pytest
from unittest.mock import patch
from fastapi import HTTPException
import ai_assistant as ai
from psycopg import OperationalError


@pytest.mark.parametrize('error,status',[(TimeoutError(),504),(ConnectionError(),502)])
def test_llm_errors(monkeypatch,error,status):
    monkeypatch.setenv('LLM_BASE_URL','http://ollama:11434')
    with patch.object(ai,'build_opener') as opener:
        opener.return_value.open.side_effect=error
        with pytest.raises(HTTPException) as exc:
            ai.generate([])
    assert exc.value.status_code==status


def test_context_db_failure():
    with patch.object(ai,'read_context',side_effect=OperationalError('private')):
        with pytest.raises(HTTPException) as exc:
            ai.context_for(None,None,None,None,None)
    assert exc.value.status_code==503 and 'private' not in exc.value.detail
