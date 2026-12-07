
import os
import json
import urllib.request
import urllib.error
from dotenv import load_dotenv

load_dotenv()

api_key = os.getenv("GEMINI_API_KEY")
model = os.getenv("LLM_MODEL", "gemini-2.0-flash")

if not api_key:
    print("ERROR: GEMINI_API_KEY not found in .env")
    raise SystemExit

url = (
    f"https://generativelanguage.googleapis.com/v1beta/"
    f"models/{model}:generateContent?key={api_key}"
)

payload = {
    "contents": [
        {
            "parts": [
                {"text": "Reply with: Gemini API connection successful"}
            ]
        }
    ]
}

request = urllib.request.Request(
    url,
    data=json.dumps(payload).encode("utf-8"),
    headers={"Content-Type": "application/json"},
    method="POST"
)

try:
    with urllib.request.urlopen(request, timeout=30) as response:
        result = json.loads(response.read().decode("utf-8"))
        answer = result["candidates"][0]["content"]["parts"][0]["text"]
        print("SUCCESS: Gemini API is working!")
        print("Response:", answer)

except urllib.error.HTTPError as error:
    print("API ERROR:", error.code)
    print(error.read().decode("utf-8"))

except Exception as error:
    print("CONNECTION ERROR:", str(error))
