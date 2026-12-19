"""One Sarvam chat completion. Reads SARVAM_API_KEY from the environment only."""

import os
import sys

from sarvamai import SarvamAI


def main() -> int:
    key = os.environ.get("SARVAM_API_KEY", "")
    if not key:
        print("SARVAM_API_KEY is not set (paste it into .env, never into code)", file=sys.stderr)
        return 2
    client = SarvamAI(api_subscription_key=key)
    reply = client.chat.completions(
        messages=[{"role": "user", "content": "Reply with one short sentence: what is CVAT?"}],
        model="sarvam-105b-conversations",
    )
    print(reply.choices[0].message.content)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())