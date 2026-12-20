"""Generate two virtual keys in LiteLLM for demo users (alice, bob)."""
from __future__ import annotations

import os
import requests


def main() -> None:
    base_url = os.getenv("LITELLM_ADMIN_URL", "http://localhost:4000").rstrip("/")
    master_key = os.getenv("LITELLM_MASTER_KEY", "sk-master-local-demo")
    headers = {"Authorization": f"Bearer {master_key}", "Content-Type": "application/json"}

    users = [
        ("user_alice", os.getenv("LITELLM_KEY_ALICE", "sk-autoeda-alice")),
        ("user_bob", os.getenv("LITELLM_KEY_BOB", "sk-autoeda-bob")),
    ]
    for user_id, key in users:
        resp = requests.post(
            f"{base_url}/key/generate",
            headers=headers,
            json={"user_id": user_id, "key": key, "models": ["qwen-local", "qwen2.5-coder:latest"]},
            timeout=15,
        )
        print(f"[litellm] {user_id}: status={resp.status_code} body={resp.text[:200]}")


if __name__ == "__main__":
    main()
