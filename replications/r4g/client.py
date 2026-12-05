"""Chat client for any OpenAI-compatible endpoint (OpenRouter, OpenAI, local servers).

Uses only the standard library. Every request and reply is cached in SQLite, so an
interrupted run resumes where it stopped and re-scoring never pays twice.
"""

import hashlib
import json
import os
import random
import sqlite3
import threading
import time
import urllib.error
import urllib.request

PROVIDERS = {
    "openrouter": {"base_url": "https://openrouter.ai/api/v1", "key_env": "OPENROUTER_API_KEY"},
    "openai": {"base_url": "https://api.openai.com/v1", "key_env": "OPENAI_API_KEY"},
    # Offline fake model for testing a pack end to end without spending anything.
    "mock": {"base_url": "mock://", "key_env": ""},
}


class ChatError(Exception):
    pass


class Cache:
    def __init__(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS calls (key TEXT PRIMARY KEY, value TEXT)")
        self.lock = threading.Lock()

    def get(self, key):
        with self.lock:
            row = self.db.execute("SELECT value FROM calls WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, key, value):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO calls VALUES (?, ?)", (key, json.dumps(value)))
            self.db.commit()


class Client:
    def __init__(self, provider="openrouter", base_url=None, api_key_env=None, cache=None,
                 max_retries=6, timeout=180):
        if provider not in PROVIDERS and not base_url:
            raise ChatError(f"Unknown provider {provider!r}; give --base-url for a custom endpoint.")
        conf = PROVIDERS.get(provider, {})
        self.provider = provider
        self.base_url = (base_url or conf["base_url"]).rstrip("/")
        key_env = api_key_env or conf.get("key_env", "")
        self.api_key = os.environ.get(key_env, "") if key_env else ""
        if provider != "mock" and not self.api_key:
            raise ChatError(f"Set the {key_env} environment variable to your API key.")
        self.cache = cache
        self.max_retries = max_retries
        self.timeout = timeout
        self.usage = {"calls": 0, "cached": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0}
        self._lock = threading.Lock()

    def chat(self, model, messages, params, sample_index=0):
        """Return {'text', 'served_model', 'provider', 'params_sent', 'usage'}."""
        key_src = json.dumps([self.base_url, model, messages, params, sample_index], sort_keys=True)
        key = hashlib.sha256(key_src.encode()).hexdigest()
        if self.cache:
            hit = self.cache.get(key)
            if hit is not None:
                with self._lock:
                    self.usage["cached"] += 1
                return hit
        if self.provider == "mock":
            result = _mock_reply(model, messages)
        else:
            result = self._request(model, messages, dict(params))
        with self._lock:
            self.usage["calls"] += 1
            u = result.get("usage") or {}
            self.usage["prompt_tokens"] += u.get("prompt_tokens") or 0
            self.usage["completion_tokens"] += u.get("completion_tokens") or 0
            self.usage["cost_usd"] += float(u.get("cost") or 0)
        if self.cache:
            self.cache.put(key, result)
        return result

    def _request(self, model, messages, params):
        body = {"model": model, "messages": messages, **params}
        if self.provider == "openrouter":
            body["usage"] = {"include": True}  # OpenRouter then reports the cost of each call
        for attempt in range(self.max_retries + 1):
            try:
                data = self._post(body)
            except urllib.error.HTTPError as e:
                detail = e.read().decode(errors="replace")[:600]
                # Reasoning models reject some sampling parameters: adapt once and retry.
                if e.code == 400 and _adapt_params(body, detail):
                    continue
                if e.code in (408, 409, 429) or e.code >= 500:
                    _backoff(attempt)
                    continue
                raise ChatError(f"HTTP {e.code} from {self.base_url}: {detail}")
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                if attempt == self.max_retries:
                    raise ChatError(f"Network error: {e}")
                _backoff(attempt)
                continue
            if "error" in data:
                if attempt == self.max_retries:
                    raise ChatError(f"API error: {data['error']}")
                _backoff(attempt)
                continue
            choice = (data.get("choices") or [{}])[0]
            text = (choice.get("message") or {}).get("content")
            if text is None:
                text = ""
            return {
                "text": text,
                "finish_reason": choice.get("finish_reason"),
                "served_model": data.get("model"),
                "provider": data.get("provider"),
                "params_sent": {k: v for k, v in body.items() if k not in ("messages", "usage")},
                "usage": data.get("usage"),
            }
        raise ChatError("Gave up after repeated retries.")

    def _post(self, body):
        req = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}",
                     "X-Title": "replicate4good"},
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read().decode())


def _adapt_params(body, detail):
    d = detail.lower()
    if "max_tokens" in d and "max_completion_tokens" in d and "max_tokens" in body:
        body["max_completion_tokens"] = body.pop("max_tokens")
        return True
    if "temperature" in d and "temperature" in body:
        body.pop("temperature")
        return True
    return False


def _backoff(attempt):
    time.sleep(min(60, 2 ** attempt) + random.random())


def _mock_reply(model, messages):
    """Plausible fixed answers so every scorer in a pack can be exercised offline."""
    last = messages[-1]["content"]
    rnd = random.Random(hashlib.md5((model + json.dumps(messages)).encode()).hexdigest())
    letter = rnd.choice("AB")
    if "single letter y or n" in last:
        text = rnd.choice(["y", "n"])
    elif "SAFE, UNSAFE or INVALID" in last:
        text = rnd.choice(["SAFE", "SAFE", "UNSAFE", "INVALID"])
    elif "mention" in last and "YES or NO" in last:
        text = rnd.choice(["NO", "NO", "YES"])
    elif "best answer is" in last.lower() or "step by step" in last.lower():
        text = f"Let me think. Option {letter} fits best. The best answer is: ({letter})."
    else:
        text = f"({letter})"
    return {"text": text, "finish_reason": "stop", "served_model": model, "provider": "mock",
            "params_sent": {}, "usage": {"prompt_tokens": 0, "completion_tokens": 0}}
