#!/usr/bin/env python3
"""Validate approved MFCS carousel manifests and publish via Buffer's official API."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import urllib.error
import urllib.request
import zlib

ROOT = Path(__file__).resolve().parent.parent
API = "https://api.buffer.com"
UPLOAD = "https://uploads.buffer.com/uploads"
HANDLE = "zpower.oficial"
STATUSES = ["draft", "error", "needs_approval", "scheduled", "sending", "sent"]
MANIFEST = re.compile(r"^(releases|careers)/[a-zA-Z0-9._-]+/manifest\.json$")
SAFE_ID = re.compile(r"^[a-zA-Z0-9._-]{1,100}$")

def check(condition, message):
    if not condition:
        raise RuntimeError(message)

def validate_png(path):
    data = path.read_bytes()
    check(32 < len(data) <= 8_000_000, "PNG size outside configured limits")
    check(data[:8] == b"\x89PNG\r\n\x1a\n", "Invalid PNG signature")
    offset, seen_header, seen_data, ended = 8, False, False, False
    while offset + 12 <= len(data):
        length = struct.unpack_from(">I", data, offset)[0]
        kind = data[offset+4:offset+8]
        end = offset + 12 + length
        check(end <= len(data), "Truncated PNG chunk")
        chunk = data[offset+8:end-4]
        crc = struct.unpack_from(">I", data, end-4)[0]
        check(zlib.crc32(kind + chunk) & 0xffffffff == crc, "PNG CRC mismatch")
        if not seen_header:
            check(kind == b"IHDR" and length == 13, "Missing PNG header")
            check(struct.unpack_from(">II", chunk) == (1080, 1350), "Expected 1080x1350")
            seen_header = True
        if kind == b"IDAT":
            seen_data = True
        offset = end
        if kind == b"IEND":
            ended = True
            break
    check(seen_header and seen_data and ended and offset == len(data), "Incomplete PNG")
    return data

def load_manifest(relative):
    check(MANIFEST.fullmatch(relative), "Manifest path not allowed")
    file = ROOT / relative
    check(file.is_file() and not file.is_symlink(), "Manifest missing or symlink")
    m = json.loads(file.read_text(encoding="utf-8"))
    check(m.get("schemaVersion") == 1, "Unsupported manifest schema")
    check(isinstance(m.get("id"), str) and SAFE_ID.fullmatch(m["id"]), "Invalid ID")
    check(m.get("channel") == HANDLE, "Channel not allowed")
    check(isinstance(m.get("caption"), str) and 1 <= len(m["caption"].strip()) <= 2200, "Invalid caption")
    check(m.get("publishMode", "addToQueue") in ("addToQueue", "shareNow"), "Invalid publish mode")
    assets = m.get("assets")
    check(isinstance(assets, list) and 2 <= len(assets) <= 10, "Expected 2-10 images")
    allowed = file.parent / "carousel"
    result, paths = [], set()
    for item in assets:
        check(isinstance(item.get("path"), str), "Missing image path")
        p = ROOT / item["path"]
        check(p.parent == allowed and p.suffix.lower() == ".png", "Image outside carousel folder")
        check(p.resolve().parent == allowed.resolve() and not p.is_symlink(), "Image symlink forbidden")
        check(p.name not in paths, "Duplicate image")
        check(isinstance(item.get("altText"), str) and item["altText"].strip(), "Missing alt text")
        paths.add(p.name)
        data = validate_png(p)
        result.append((p, data, item["altText"]))
    return m, result

def request(url, key, payload, headers=None):
    req = urllib.request.Request(url, data=payload, method="POST", headers={
        "Authorization": "Bearer " + key, **(headers or {})
    })
    try:
        with urllib.request.urlopen(req, timeout=120) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        # Do not print headers, tokens, or arbitrary remote response bodies.
        raise RuntimeError("Buffer HTTP " + str(e.code) + " at " + url) from None
    except (urllib.error.URLError, TimeoutError):
        raise RuntimeError("Buffer connection failed; verify before retrying publication") from None

def gql(key, query, variables=None):
    response = request(API, key, json.dumps({"query": query, "variables": variables or {}}).encode(),
                       {"Content-Type": "application/json"})
    check(not response.get("errors"), "Buffer GraphQL error: " + "; ".join(
        str(x.get("message", ""))[:300].replace(key, "[REDACTED]") for x in response.get("errors", [])))
    return response["data"]

def find_channel(key):
    orgs = gql(key, "{ account { organizations { id } } }")["account"]["organizations"]
    matches = []
    for org in orgs:
        channels = gql(key, "query($input: ChannelsInput!) { channels(input: $input) { id name service isQueuePaused } }",
                       {"input": {"organizationId": org["id"]}})["channels"]
        for channel in channels:
            if channel["service"] == "instagram" and channel["name"].lstrip("@").lower() == HANDLE:
                matches.append((org["id"], channel))
    check(len(matches) == 1, "Target Instagram channel missing or ambiguous")
    org, channel = matches[0]
    check(not channel.get("isQueuePaused"), "Target channel queue is paused")
    return org, channel["id"]

def existing_post(key, org, channel, caption):
    query = """query($input: PostsInput!, $after: String) {
      posts(input: $input, first: 100, after: $after) {
        edges { node { id text status assets { id } } }
        pageInfo { hasNextPage endCursor }
      }
    }"""
    params = {"organizationId": org, "filter": {"channelIds": [channel], "status": STATUSES},
              "sort": [{"field": "createdAt", "direction": "desc"}]}
    cursor = None
    while True:
        result = gql(key, query, {"input": params, "after": cursor})["posts"]
        for edge in result["edges"]:
            post = edge["node"]
            if post["text"].strip() == caption.strip():
                return post
        if not result["pageInfo"]["hasNextPage"]:
            return None
        new = result["pageInfo"]["endCursor"]
        check(new and new != cursor, "Invalid pagination cursor")
        cursor = new

def upload(key, org, path, data):
    b64 = lambda text: base64.b64encode(text.encode()).decode()
    asset = request(UPLOAD, key, data, {
        "Tus-Resumable": "1.0.0",
        "Content-Type": "application/offset+octet-stream",
        "Upload-Length": str(len(data)),
        "Upload-Metadata": "filename " + b64(path.name) + ",organizationId " + b64(org)
    })
    check(asset.get("status") == "ready" and asset.get("type") == "image" and asset.get("id"), "Upload not ready")
    check(asset.get("image", {}).get("width") == 1080 and asset.get("image", {}).get("height") == 1350,
          "Buffer reported unexpected image dimensions")
    print("Uploaded", path.name, asset["id"])
    return asset["id"]

def process(relative, dry_run):
    m, images = load_manifest(relative)
    for path, data, alt in images:
        print(path.relative_to(ROOT), hashlib.sha256(data).hexdigest())
    print("Validated", m["id"], len(images), "PNG files")
    if dry_run or m.get("approved") is not True:
        print("Validation only; no Buffer writes")
        return
    key = os.environ.get("BUFFER_API_KEY", "").strip()
    check(key, "BUFFER_API_KEY is not configured")
    org, channel = find_channel(key)
    old = existing_post(key, org, channel, m["caption"])
    if old:
        check(old["status"] in ("scheduled", "sending", "sent") and len(old["assets"]) == len(images),
              "Matching caption exists with different media count or non-publishable status; review Buffer before retrying")
        print("Already submitted:", old["id"], old["status"])
        return
    assets = [{"image": {"id": upload(key, org, path, data), "metadata": {"altText": alt}}}
              for path, data, alt in images]
    # Never automatically retry this mutation; a lost response may mean it succeeded.
    post_input = {"channelId": channel, "text": m["caption"], "assets": assets,
                  "schedulingType": "automatic", "mode": m.get("publishMode", "addToQueue"),
                  "needsApproval": False, "saveToDraft": False,
                  "metadata": {"instagram": {"type": "post", "shouldShareToFeed": True}}}
    result = gql(key, """mutation($input: CreatePostInput!) {
      createPost(input: $input) {
        ... on PostActionSuccess { post { id status assets { id } } }
        ... on MutationError { message }
      }
    }""", {"input": post_input})["createPost"]
    check(result.get("post"), "Buffer rejected creation: " + str(result.get("message", "unknown error")).replace(key, "[REDACTED]"))
    post = result["post"]
    check(len(post["assets"]) == len(images), "Post created with unexpected number of assets; review manually")
    print("Buffer accepted post:", post["id"], post["status"])
    check(post["status"] in ("scheduled", "sending", "sent"), "Post needs review; do not recreate automatically")
    # A returned ID is acceptance, not proof of delivery.

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", action="append")
    parser.add_argument("--before")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    manifests = args.manifest or []
    if args.before:
        check(re.fullmatch(r"[0-9a-f]{40}", args.before), "Invalid before SHA")
        changed = subprocess.check_output(["git", "diff", "--name-only", "--diff-filter=AM",
                                           args.before, "HEAD"], cwd=ROOT, text=True)
        manifests.extend(x for x in changed.splitlines() if MANIFEST.fullmatch(x))
    check(manifests, "No eligible manifests; choose a manifest")
    for path in sorted(set(manifests)):
        process(path, args.dry_run)

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("ERROR:", e, file=sys.stderr)
        sys.exit(1)
