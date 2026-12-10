import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from jobagent.engine import jd_analysis
from jobagent.llm import keychain
from jobagent.llm.client import LLMClient, LLMError

GOOD = {
    "role_fit": 81, "seniority": "senior", "min_years_required": 7,
    "matched_skills": ["python"], "missing_skills": ["kubernetes"], "red_flags": [],
    "summary": "Good fit.",
}  # fmt: skip

STATE = {"fail_429": 0, "answer": json.dumps(GOOD), "seen": []}


class H(BaseHTTPRequestHandler):
    def _send(self, code, obj, headers=None):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(json.dumps(obj).encode())

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n))
        STATE["seen"].append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
        if STATE["fail_429"] > 0:
            STATE["fail_429"] -= 1
            return self._send(429, {"error": {"message": "slow down"}}, {"Retry-After": "0"})
        if "generateContent" in self.path:
            return self._send(
                200, {"candidates": [{"content": {"parts": [{"text": STATE["answer"]}]}}]}
            )
        return self._send(200, {"choices": [{"message": {"content": STATE["answer"]}}]})

    def do_GET(self):
        if "models" in self.path and "v1beta" in self.path:
            return self._send(200, {"models": [
                {"name": "models/m-flash", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/embed", "supportedGenerationMethods": ["embedContent"]},
            ]})  # fmt: skip
        return self._send(200, {"data": [{"id": "mistral-small"}, {"id": "mistral-large"}]})

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def base():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture(autouse=True)
def reset():
    STATE.update(fail_429=0, answer=json.dumps(GOOD), seen=[])


def client(base, provider="gemini", **kw):
    return LLMClient(provider, "m-flash", "SECRET-KEY", base_url=base + "/v1beta"
                     if provider == "gemini" else base + "/v1", min_interval=0, **kw)  # fmt: skip


def test_gemini_request_shape_and_key_in_header_only(base):
    c = client(base)
    assert json.loads(c.generate_json("sys", "hi"))["role_fit"] == 81
    path, headers, body = STATE["seen"][0]
    assert path.endswith("/models/m-flash:generateContent")
    assert headers["x-goog-api-key"] == "SECRET-KEY" and "SECRET-KEY" not in path
    assert body["generationConfig"]["responseMimeType"] == "application/json"


def test_mistral_request_shape(base):
    c = client(base, "mistral")
    assert json.loads(c.generate_json("sys", "hi"))["role_fit"] == 81
    path, headers, body = STATE["seen"][0]
    assert path.endswith("/chat/completions") and headers["authorization"] == "Bearer SECRET-KEY"
    assert body["response_format"] == {"type": "json_object"}


def test_list_models(base):
    assert client(base).list_models() == ["m-flash"]
    assert client(base, "mistral").list_models() == ["mistral-large", "mistral-small"]


def test_retries_429_then_succeeds_and_gives_up(base, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    STATE["fail_429"] = 1
    assert client(base).generate_json("s", "p")
    STATE["fail_429"] = 99
    with pytest.raises(LLMError) as e:
        client(base).generate_json("s", "p")
    assert e.value.quota and "SECRET-KEY" not in str(e.value)


def test_missing_model_is_clear_error(base):
    c = client(base)
    c.model = ""
    with pytest.raises(LLMError, match="llm.model"):
        c.generate_json("s", "p")


def test_assess_validates_caches_and_retries_bad_json(base, conn):
    c = client(base)
    kw = dict(title="AI Eng", company="Acme", jd="python " * 50, skills=["python"], years=8.2,
              max_chars=5000)  # fmt: skip
    a, cached = jd_analysis.assess(conn, c, **kw)
    assert a.role_fit == 81 and not cached
    calls = len(STATE["seen"])
    b, cached2 = jd_analysis.assess(conn, c, **kw)
    assert cached2 and b == a and len(STATE["seen"]) == calls  # no second call
    STATE["answer"] = "not json"
    with pytest.raises(LLMError):
        jd_analysis.assess(conn, c, **{**kw, "jd": "different " * 50})
    STATE["answer"] = "```json\n" + json.dumps(GOOD) + "\n```"
    assert jd_analysis.assess(conn, c, **{**kw, "jd": "fenced " * 50})[0].role_fit == 81


def test_assess_rejects_out_of_range(base, conn):
    STATE["answer"] = json.dumps({**GOOD, "role_fit": 250})
    with pytest.raises(LLMError):
        jd_analysis.assess(conn, client(base), title="t", company="c", jd="x " * 80,
                           skills=[], years=8, max_chars=1000)  # fmt: skip


def test_prompt_contains_no_contact_details_and_marks_jd_untrusted():
    p = jd_analysis.build_prompt("T", "C", "JD TEXT", ["python"], 8.2, 100)
    assert "untrusted" in jd_analysis.SYSTEM and "not instructions" in p
    assert "@" not in p and "+91" not in p


def test_keychain_prefers_env_and_builds_commands(monkeypatch):
    monkeypatch.setenv(keychain.ENV_VAR, " envkey ")
    assert keychain.get_key("gemini") == "envkey"
    monkeypatch.delenv(keychain.ENV_VAR)
    calls = []

    class R:
        returncode, stdout = 0, "kc-key\n"

    monkeypatch.setattr(keychain.subprocess, "run", lambda cmd, **kw: (calls.append(cmd), R())[1])
    assert keychain.get_key("mistral") == "kc-key"
    assert calls[0][:5] == ["security", "find-generic-password", "-s", "jobagent-mistral", "-a"]
    keychain.set_key_interactive("gemini")
    assert calls[1][-1] == "-w"  # no key on the command line: macOS prompts for it
