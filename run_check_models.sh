uv run --env-file .env python -c "
from google import genai
client = genai.Client()
for m in client.models.list():
    actions = getattr(m, 'supported_actions', []) or []
    if 'generateContent' in actions:
        print(m.name)
"