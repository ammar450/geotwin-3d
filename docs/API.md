# HTTP API

The browser uses the same API. The full description is served at
`/api/openapi.json` and kept in `packages/contracts/openapi.json`, the analysis tools in `tools.json`.
When the API runs from source, <http://127.0.0.1:8100/api/docs> shows it interactively. That page loads
scripts from the internet, so it does not work behind the gateway.

- Sign in with `POST /api/auth/login`. The session is a cookie.
- Every write needs the header `X-GeoTwin: 1`.
- Upload: `POST /projects/{id}/uploads`, `PUT .../uploads/{id}?offset=n` per chunk, then
  `POST .../uploads/{id}/complete`. After an interruption, ask for the upload to learn the offset.
- Analysis: `POST /projects/{id}/analysis/{tool}` returns a result at once or a job to poll.
- `409` means the record changed since you read it, or that a step is not possible yet.

`datasets/load_demo.py` is a complete example client.
