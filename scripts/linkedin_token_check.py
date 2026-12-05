"""
Check that the LinkedIn token in .env works, without the Streamlit app.

Run by hand only:  python scripts/linkedin_token_check.py

By default this only calls /v2/userinfo, which reads and posts nothing.
Pass --post to also publish a public test post to LinkedIn (it will appear on
your profile and has to be deleted by hand).

This file used to live at the repo root as linkedin_test.py, where pytest
collected it and ran the public test post on every plain `pytest` run.
"""
import os
import sys

import requests
from dotenv import load_dotenv


def main(argv):
    load_dotenv(override=True)

    token = os.environ.get("LINKEDIN_ACCESS_TOKEN")
    urn = os.environ.get("LINKEDIN_PERSON_URN")

    print(f"Token set: {'yes' if token else 'NO'} (length {len(token) if token else 0})")
    print(f"Person URN: {urn}")
    print()

    if not token or not urn:
        print("ERROR: Missing token or URN in .env")
        return 1

    print("--- Verify token via /v2/userinfo ---")
    r = requests.get(
        "https://api.linkedin.com/v2/userinfo",
        headers={"Authorization": f"Bearer {token}"},
        timeout=15,
    )
    print(f"Status: {r.status_code}")
    print(f"Response: {r.text[:300]}")
    print()

    if "--post" not in argv:
        print("Skipping the test post. Pass --post to publish one.")
        return 0

    print("--- POST a public test message ---")
    payload = {
        "author": urn,
        "lifecycleState": "PUBLISHED",
        "specificContent": {
            "com.linkedin.ugc.ShareContent": {
                "shareCommentary": {"text": "Test post from API - please ignore"},
                "shareMediaCategory": "NONE",
            }
        },
        "visibility": {"com.linkedin.ugc.MemberNetworkVisibility": "PUBLIC"},
    }
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "X-Restli-Protocol-Version": "2.0.0",
    }
    r = requests.post(
        "https://api.linkedin.com/v2/ugcPosts",
        json=payload,
        headers=headers,
        timeout=15,
    )
    print(f"Status: {r.status_code}")
    print(f"Response: {r.text[:500]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
