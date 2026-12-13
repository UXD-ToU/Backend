# Android release compatibility checklist

Google Play bundle versioning and upload signing are controlled in the Frontend repository. The empty-bundle and upgrade validation errors do not require changes to FastAPI endpoints, database schemas, or deployment configuration.

Before rollout:
- Verify GET /health returns HTTP 200 with {"status":"ok"} on the deployed HTTPS backend.
- Run the existing backend suite with python -m pytest -q in the configured development environment.
- Verify the released Android app reaches the intended production API, including gift analysis and tournament flows.
- If browser-origin requests fail, inspect the actual request Origin and configured TOU_CORS_ORIGINS; do not enable unrestricted origins to bypass validation.
- Confirm existing app installations can update and retain expected user data. Do not change API contracts or deploy backend changes solely to increase the Android versionCode.

No backend runtime changes are required for the Play Console errors described above.
