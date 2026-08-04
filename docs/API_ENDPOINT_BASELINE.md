# API endpoint baseline

Frozen on 2026-08-03 before the production upgrade. This inventory is enforced
by `tests/test_api_smoke.py`; intentional contract changes must update both.

| Method | Path | Baseline smoke behavior |
|---|---|---|
| GET | `/` | Returns the application shell |
| POST | `/api/auth/register` | Creates an account and HttpOnly cookie session |
| POST | `/api/auth/login` | Authenticates by username or email |
| POST | `/api/auth/refresh` | Rotates the refresh token |
| POST | `/api/auth/logout` | Revokes the current refresh token |
| POST | `/api/auth/logout-all` | Revokes every session for the user |
| GET | `/api/auth/me` | Returns the authenticated user summary |
| GET | `/api/providers` | Returns the server-maintained provider capability catalog |
| GET/POST | `/api/settings/api-credentials` | Lists or creates current-user encrypted provider credentials |
| PUT/DELETE/POST | `/api/settings/api-credentials/{id}` | Updates, soft-deletes, or non-billing tests an owned credential |
| GET/POST | `/api/settings/api-credentials/{id}/models` | Lists or creates owned upstream model mappings |
| POST | `/api/provider-mappings/validate` | Strictly validates declarative REST mappings |
| PUT | `/api/provider-mappings/{id}` | Saves a new immutable mapping version |
| GET | `/api/models` | Returns the model map |
| GET | `/api/system/capacity` | Returns model capacity using the test database |
| GET | `/api/diagnostics` | Runs offline with all external services disabled |
| POST | `/api/conversations` | Creates a local-user conversation |
| GET | `/api/conversations` | Lists conversations |
| GET | `/api/conversations/{conversation_id}/messages` | Lists conversation messages |
| POST | `/api/messages` | Creates a message in an existing conversation |
| PATCH | `/api/conversations/{conversation_id}` | Updates a conversation |
| DELETE | `/api/conversations/{conversation_id}` | Deletes a conversation |
| POST | `/api/cost/estimate` | Rejects an unknown model before external work |
| POST | `/api/create_task` | Rejects an unknown model before external work |
| GET | `/api/check_status/{task_id}` | Returns 404 for an unknown task |
| GET | `/api/tasks` | Lists tasks |
| DELETE | `/api/tasks/{task_id}` | Returns 404 for an unknown task |
| GET | `/api/video/{task_id}` | Returns 404 for an unknown task |
| GET | `/api/media/library` | Lists media |
| GET | `/api/media/library/mentions` | Lists mention candidates |
| GET | `/api/media/library/stats` | Returns media statistics |
| DELETE | `/api/media/{item_id}` | Returns 404 for an unknown media item |
| GET | `/api/media/{item_id}/content` | Authorizes and streams an owned media object |
| POST | `/api/upload` | Requires multipart file and path fields |

All non-auth `/api/*` operations require an access cookie. Provider
settings and local-user ownership behavior remain only as a short migration
compatibility baseline; P3-P5 replace their internals with per-user contracts.
