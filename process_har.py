# Script to reduce a HAR capture to the minimal API payloads used by the Somfy client.
# It strips common browser headers and response HTML to make the capture easier to inspect.
import json

INPUT_FILE = "capture.har"
OUTPUT_FILE = "capture-min.json"

IGNORE_HEADERS = {
    "accept",
    "accept-encoding",
    "accept-language",
    "cache-control",
    "connection",
    "content-length",
    "content-type",
    "host",
    "keep-alive",
    "origin",
    "referer",
    "sec-fetch-site",
    "sec-fetch-mode",
    "sec-fetch-dest",
    "sec-ch-ua",
    "sec-ch-ua-mobile",
    "sec-ch-ua-platform",
    "user-agent",
    "x-requested-with",
}

def clean_headers(headers):
    # Remove headers that are not useful for API analysis or that vary per browser.
    return [
        h for h in headers
        if h.get("name", "").lower() not in IGNORE_HEADERS
    ]

def clean_response_content(content):
    # Keep only the response MIME type and body text, dropping HTML pages.
    mime_type = content.get("mimeType")
    text = content.get("text")

    if isinstance(text, str):
        if text.lstrip().lower().startswith("<!doctype html>"):
            text = ""

    return {
        "mimeType": mime_type,
        "text": text,
    }

with open(INPUT_FILE, "r", encoding="utf-8") as f:
    har = json.load(f)

seen_methods = set()
filtered_entries = []

for entry in har["log"]["entries"]:
    request = entry.get("request", {})
    response = entry.get("response", {})

    post_data = request.get("postData")
    parsed_body = None
    method_name = None

    if post_data and "text" in post_data:
        try:
            parsed_body = json.loads(post_data["text"])

            if isinstance(parsed_body, dict):
                method_name = parsed_body.get("method")

        except Exception:
            parsed_body = post_data["text"]

    # Keep only the first occurrence of each API method
    if method_name:
        if method_name in seen_methods:
            continue
        seen_methods.add(method_name)

    filtered_entries.append({
        "request": {
            "method": request.get("method"),
            "url": request.get("url"),
            "headers": clean_headers(request.get("headers", [])),
            "queryString": request.get("queryString", []),
            "body": parsed_body,
        },
        "response": {
            "status": response.get("status"),
            "headers": clean_headers(response.get("headers", [])),
            "content": clean_response_content(
                response.get("content", {})
            ),
        },
    })

result = {
    "entries": filtered_entries
}

with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
    json.dump(result, f, indent=2)

print(f"Kept {len(filtered_entries)} unique API methods.")
print(f"Wrote {OUTPUT_FILE}")