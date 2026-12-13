"""Onboard or inspect the dedicated owner in a validated, loopback-only HA lab."""

import asyncio
import hashlib
import json
import re
import sys
from pathlib import Path

import aiohttp

BASE = "http://127.0.0.1:8123"
CLIENT_ID = BASE + "/"
CLIENT = {"client_id": CLIENT_ID, "redirect_uri": CLIENT_ID + "?auth_callback=1"}
USER, NAME, VERSION = "cts400tester", "CTS400 Lab Tester", "2026.12.2"
STEPS = ("user", "core_config", "analytics", "integration")
MARKETPLACE_WAIT = 60  # The HTTP frontend can serve while Core is still bootstrapping.


class LabError(Exception):
    """Safe to report: never include server messages, credentials or flow IDs."""


def require(condition, message):
    if not condition:
        raise LabError(message)


async def no_redirect(*_):
    # ws_connect, unlike request, has no allow_redirects argument.
    raise LabError("unexpected redirect from local HA")


async def request(session, method, path, **kwargs):
    async with session.request(method, BASE + path, allow_redirects=False, **kwargs) as res:
        label = "login" if path.startswith("/auth/login_flow/") else path
        require(res.status == 200, f"{label}: HTTP {res.status}")
        if path != "/auth/revoke":  # revocation returns an empty 200
            return await res.json()


async def pending_steps(session):
    async with session.get(BASE + "/api/onboarding", allow_redirects=False) as res:
        if res.status == 404:  # After an onboarded restart HA no longer registers the view.
            return set()
        require(res.status == 200, f"onboarding status: HTTP {res.status}")
        rows = await res.json()
    require(isinstance(rows, list) and len(rows) == len(STEPS), "unknown onboarding state")
    steps = {row["step"]: row["done"] for row in rows}
    require(steps.keys() == set(STEPS) and all(type(v) is bool for v in steps.values()),
            "unknown onboarding steps")
    require(steps["user"] or not any(steps.values()), "inconsistent unclaimed state")
    return {step for step, done in steps.items() if not done}


def read_password():
    with Path("/run/secrets/lab_password").open("rb") as secret:
        raw = secret.read(131)  # 128 bytes + optional CRLF + overflow check
    # A piped Podman secret can have one line terminator. Never strip password spaces.
    raw = raw[:-2] if raw.endswith(b"\r\n") else raw.removesuffix(b"\n")
    require(20 <= len(raw) <= 128 and all(32 <= byte <= 126 for byte in raw), "invalid lab password file")
    return raw.decode("ascii")


async def auth_code(session, create):
    credentials = {"client_id": CLIENT_ID, "username": USER, "password": read_password()}
    if create:
        reply = await request(session, "POST", "/api/onboarding/users",
                              json={**credentials, "name": NAME, "language": "en"})
        return reply["auth_code"]
    flow = await request(session, "POST", "/auth/login_flow",
                         json={**CLIENT, "handler": ["homeassistant", None]})
    flow_id = flow.get("flow_id", "")
    require(flow.get("type") == "form" and re.fullmatch(r"[0-9a-f]{32}", flow_id), "unexpected login form")
    reply = await request(session, "POST", f"/auth/login_flow/{flow_id}", json=credentials)
    require(reply.get("type") == "create_entry", "lab password login not completed")
    return reply["result"]


async def command(ws, seq, name):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + MARKETPLACE_WAIT
    while True:
        await ws.send_json({"id": seq, "type": name})
        msg = await ws.receive_json()
        require(msg.get("type") == "result" and msg.get("id") == seq, f"unexpected {name} reply")
        if msg.get("success") is True:
            return msg["result"]
        error = msg.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        # Core hasn't registered the command yet, or Marketplace has no loaded entry yet.
        require(msg.get("success") is False and name == "marketplace/info"
                and code in ("unknown_command", "not_loaded"), f"{name} rejected")
        require(loop.time() < deadline, f"{name} not ready after {MARKETPLACE_WAIT} seconds ({code})")
        seq += 1  # HA requires increasing IDs on this authenticated socket.
        await asyncio.sleep(1)


async def finish_and_report(session, token, pending):
    headers = {"Authorization": f"Bearer {token}"}
    version = (await request(session, "GET", "/api/config", headers=headers))["version"]
    require(version == VERSION, "unexpected HA version")
    async with session.ws_connect(BASE + "/api/websocket") as ws:
        require((await ws.receive_json()).get("type") == "auth_required", "unexpected WebSocket greeting")
        await ws.send_json({"type": "auth", "access_token": token})
        require((await ws.receive_json()).get("type") == "auth_ok", "WebSocket authentication failed")
        me = await command(ws, 1, "auth/current_user")
        # HA omits username here; the local password login (or creation code) proves USER.
        # Do not enumerate other accounts to obtain it.
        require(me["is_owner"] is True and me["name"] == NAME and me["id"], "unexpected lab owner")
        for step in STEPS[1:]:
            if step in pending:
                # The analytics step marks onboarding done, without submitting preferences.
                await request(session, "POST", "/api/onboarding/" + step, headers=headers,
                              json=CLIENT if step == "integration" else None)
        if pending:
            require(not await pending_steps(session), "onboarding still incomplete")
        info = await command(ws, 2, "marketplace/info")
    flags = {key: info[key] for key in ("warning_accepted", "github_connected")}
    require(all(type(v) is bool for v in flags.values()), "invalid Marketplace flags")
    return {"username": USER, "display_name": me["name"], "owner": me["is_owner"], "version": version,
            "user_id_digest": hashlib.sha256(me["id"].encode()).hexdigest()[:16],
            "created": "user" in pending, "resumed": bool(pending) and "user" not in pending, **flags}


async def run(mode):
    require(mode in ("onboard", "status"), "usage: lab_user.py onboard|status")
    trace = aiohttp.TraceConfig()
    trace.on_request_redirect.append(no_redirect)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20), trust_env=False,
                                     trace_configs=[trace]) as session:
        refresh = None
        try:
            async with asyncio.timeout(MARKETPLACE_WAIT + 45):
                pending = await pending_steps(session)
                if mode == "status" and pending:
                    raise LabError("lab unclaimed; run onboard" if "user" in pending
                                   else "onboarding incomplete; run onboard to resume")
                code = await auth_code(session, "user" in pending)
                tokens = await request(session, "POST", "/auth/token", data={
                    "grant_type": "authorization_code", "client_id": CLIENT_ID, "code": code})
                refresh = tokens["refresh_token"]
                require(isinstance(refresh, str) and refresh, "missing helper refresh token")
                return await finish_and_report(session, tokens["access_token"], pending)
        finally:
            if isinstance(refresh, str) and refresh:
                await request(session, "POST", "/auth/revoke", data={"token": refresh})


if __name__ == "__main__":
    try:
        require(len(sys.argv) == 2, "usage: lab_user.py onboard|status")
        print(json.dumps(asyncio.run(run(sys.argv[1]))))
    except LabError as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        sys.exit(1)
    except (aiohttp.ClientError, OSError, LookupError, TypeError, ValueError, AttributeError) as exc:
        # Library errors can contain server-controlled text. Do not mask cancellation.
        print(json.dumps({"error": f"lab request failed ({type(exc).__name__})"}), file=sys.stderr)
        sys.exit(1)
