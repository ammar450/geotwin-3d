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

## OGC API Features

`/api/ogc/{project id}` serves assets, defects and imported vector layers as GeoJSON (Part 1, Core and
GeoJSON). Create an access key under **Project settings → Connect QGIS or ArcGIS**.

In QGIS: **Layer → Add Layer → Add WFS / OGC API - Features Layer → New**, enter the address, choose
Basic authentication, any user name and the key as password.

```sh
curl -u any:gtk_... "http://localhost:3080/api/ogc/PROJECT/collections/assets/items?bbox=13.7,51.0,13.8,51.1"
```

A page holds 1,000 features unless `limit` says otherwise (at most 10,000). Follow the `next` link.
