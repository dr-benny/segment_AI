# Heat Survey Segmentation API

An HTTP API that splits walking-path survey photos into segments for heat exposure analysis.

You upload the photos of one or more routes. For each route the service orders the photos, works
out where each one was taken and how far along the route it is, asks Google Gemini to describe each
photo (shade, sky view, surface, path width, landmarks and so on), and then cuts the route into
segments wherever the surroundings change. You get the segments back as JSON.

Nothing is stored. Photos are resized in memory as they arrive and dropped when the job finishes.
The only things kept are job results (15 minutes) and the Gemini answer for each photo (7 days), so
sending the same photo again doesn't cost another API call.

## Quick start

You need [uv](https://docs.astral.sh/uv/) and a Gemini API key. uv installs Python 3.12 for you.

```bash
uv sync
cp .env.example .env
```

Edit `.env` and set at least:

```
GEMINI_API_KEY=your-gemini-key
API_KEYS=pick-a-long-random-string
```

Then start the server:

```bash
uv run heat-api
```

It listens on port 8000. Interactive docs are at http://localhost:8000/docs. If something else
already uses port 8000, run it on another port:

```bash
uv run uvicorn heat_pipeline.api.app:app --port 8001
```

Try it without spending anything on Gemini (`use_ai=false` segments by distance only):

```bash
curl -H 'X-API-Key: pick-a-long-random-string' \
  'localhost:8000/segment?use_ai=false&spacing_m=15' \
  -F 'test=@photo1.jpg' -F 'test=@photo2.jpg' -F 'test=@photo3.jpg'
```

## Configuration

All settings live in `.env`. `.env.example` lists every option with a short description. The ones
you are most likely to change:

| Setting | Default | What it does |
|---|---|---|
| `API_KEYS` | (none) | Keys clients send in `X-API-Key`, comma separated. The server won't start without one. |
| `AUTH_DISABLED` | `false` | Set to `true` to skip the key check. Local development only. |
| `GEMINI_API_KEY` | (none) | Needed for `use_ai=true`. |
| `VISION_MODEL` | `gemini-2.5-flash` | `gemini-2.5-pro` is more accurate and more expensive. |
| `VISION_CONCURRENCY` | `5` | Photos sent to Gemini at the same time. Lower it if you hit 429s from Google. |
| `SHADE_DELTA_THRESHOLD`, `SEGMENT_SIGNAL_MIN`, `MIN_SEGMENT_M`, `MAX_SEGMENT_M` | `0.25`, `2`, `20`, `100` | Default segmentation thresholds. See [Tuning](#tuning). |
| `REDIS_URL` | (none) | Use Redis for jobs and the cache instead of process memory. |
| `MAX_IMAGES`, `MAX_ROUTES` | `500`, `50` | Per request. |
| `MAX_IMAGE_MB`, `MAX_REQUEST_MB` | `20`, `1024` | Per file and per request. |
| `MAX_QUEUED_JOBS` | `4` | Jobs waiting or running at once. More than that gets a 429. |
| `CALLBACK_SECRET`, `CALLBACK_ALLOWED_HOSTS` | (none), (none) | Needed to accept `callback_url`. See [Callback](#callback). |

To generate an API key:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Give each person or system its own key, so you can revoke one without affecting the others. To
revoke or add a key, edit `API_KEYS` and restart the server. Treat keys like passwords: whoever has
one can spend your Gemini quota.

## Running with Docker

```bash
docker compose up --build
```

This runs the API alone, with jobs and the cache kept in memory. That is fine for one process, but
everything is lost when the container restarts, and you can't run more than one worker.

To keep jobs and the cache across restarts, or to run several workers, start Redis as well:

```bash
docker compose --profile redis up --build
```

and set this in `.env`:

```
REDIS_URL=redis://redis:6379/0
```

The two go together. If `REDIS_URL` is set but you start without `--profile redis`, the API can't
reach Redis and `/segment` and `/jobs` return 503.

Redis runs with persistence turned off (`--save ""`, `--appendonly no`) and a 256 MB memory cap, so
nothing is written to disk. Its port is not published outside the compose network.

The API needs about five seconds after `up` before it accepts requests. Set `API_PORT` to use a
port other than 8000.

## Using the API

Every endpoint except `/health` needs the `X-API-Key` header.

| Method | Path | |
|---|---|---|
| `GET` | `/health` | Status and the Gemini model in use |
| `POST` | `/segment` | Upload photos for one or more routes. Returns a job id. |
| `GET` | `/jobs/{job_id}` | Job status, progress and, when done, the result |
| `POST` | `/segment/from-features` | Re-segment a previous result with new thresholds, without Gemini |

### Sending photos

`POST /segment` takes `multipart/form-data`. The field name is the route name, and you repeat it
once per photo. An optional `<route>.manifest` field carries that route's `manifest.json`.

```bash
curl -H "X-API-Key: $API_KEY" 'localhost:8000/segment' \
  -F 'sukhumvit=@sukhumvit/0001.jpg' \
  -F 'sukhumvit=@sukhumvit/0002.jpg' \
  -F 'sukhumvit.manifest=@sukhumvit/manifest.json' \
  -F 'silom=@silom/0001.jpg' \
  -F 'silom=@silom/0002.jpg'
```

- Route names may contain letters, digits, `_` and `-`, up to 64 characters.
- Photos can be `.jpg`, `.jpeg`, `.png` or `.webp`. HEIC from iPhones isn't supported yet; convert to JPEG first.
- The same file name can appear in different routes. Within one route, the second copy is skipped.
- A file that can't be opened as an image is skipped with a warning; the rest of the route still runs.
- Each route is handled on its own: its own order, its own distances from 0 m, its own segments. If one
  route fails (say it has no coordinates), the others still come back.

The response is `202` with a job id:

```json
{"job_id": "8fc2f5af7581", "status": "queued", "poll": "/jobs/8fc2f5af7581"}
```

Photos are resized while the request is being read, so the 202 can take a while for big uploads
(about nine seconds for 40 photos of 9 MB each). Give your client a generous timeout.

Query parameters, all optional:

| Parameter | Default | |
|---|---|---|
| `use_ai` | `true` | `false` skips Gemini and cuts by distance only |
| `order` | `auto` | How to order photos within a route: `auto`, `upload`, `filename`, `timestamp` |
| `spacing_m` | | Assumed metres between photos, for routes without coordinates |
| `shade_delta_threshold`, `segment_signal_min`, `min_segment_m`, `max_segment_m` | from `.env` | Thresholds for this request |
| `concurrency` | from `.env` | Photos sent to Gemini at once, 1 to 50 |
| `no_cache` | `false` | `true` ignores cached Gemini answers (new answers are still cached) |
| `callback_url` | | Get notified when the job ends — see [Callback](#callback) |

### Callback

Instead of polling, pass `callback_url` and the API calls it once the job reaches `succeeded` or
`failed`:

```bash
curl -H "X-API-Key: $API_KEY" \
  'localhost:8000/segment?callback_url=https://dashboard.example.com/api/segments/callback' \
  -F 'sukhumvit=@sukhumvit/0001.jpg'
```

- The host of `callback_url` must be listed in the server's `CALLBACK_ALLOWED_HOSTS` (comma-separated,
  no scheme/port). An unlisted host gets a `422` immediately — the job is never created. Without
  `CALLBACK_ALLOWED_HOSTS` set, no `callback_url` is accepted at all, and requests without one behave
  exactly as before.
- When the job ends, the API sends:

  ```http
  POST <callback_url>
  X-Callback-Secret: <CALLBACK_SECRET>
  Content-Type: application/json

  {"job_id": "8fc2f5af7581", "status": "succeeded"}
  ```

  The body never carries the result — fetch it with `GET /jobs/{job_id}` once notified, since a result
  can exceed what some clients (e.g. a Lambda) can receive directly.
- A failed callback delivery is retried with exponential backoff, up to `CALLBACK_MAX_RETRIES` times,
  and never changes the job's own `status`. The job itself still finishes and stays available for
  `JOB_TTL_S` either way, so a client that missed the callback can still poll for it.

### Getting the result

Poll the job until `status` is `succeeded` or `failed`:

```bash
curl -H "X-API-Key: $API_KEY" localhost:8000/jobs/8fc2f5af7581
```

While it runs, `progress` shows how many photos are done, overall and per route:

```json
{
  "status": "running",
  "progress": {"done": 7, "total": 20, "by_route": {"sukhumvit": {"done": 5, "total": 10}, "silom": {"done": 2, "total": 10}}}
}
```

When it's done, `result.routes` has one entry per route:

```json
{
  "route": "sukhumvit",
  "status": "ok",
  "error": null,
  "n_images": 10,
  "total_distance_m": 222.39,
  "order_source": "manifest",
  "warnings": ["10 images have no GPS in EXIF, using coordinates from manifest.json"],
  "failed_images": [],
  "n_cache_hits": 0,
  "images": [
    {"seq": 1, "filename": "0001.jpg", "lat": 13.7004, "lon": 100.5, "gps_source": "manifest_json",
     "cum_distance_m": 0.0, "features": {"shade_ratio_visible": 0.6, "landmark_detected": "none", "...": "..."}}
  ],
  "segments": [
    {"name": "segment_01_shaded_treeline", "n_images": 4, "length_m": 133.4,
     "filenames": ["0001.jpg", "0002.jpg", "0003.jpg", "0004.jpg"],
     "start_reason": "survey start", "end_reason": "landmark: intersection",
     "avg": {"shade_ratio_visible": 0.65, "sky_view_factor_proxy": 0.3, "greenery_level": 0.5},
     "mode": {"surface_type": "concrete", "path_width_class": "medium", "...": "..."},
     "reason_text": "..."}
  ],
  "log": ["[cut] before 0005.jpg: LANDMARK=intersection (len 133.4m)"]
}
```

`warnings` and `log` are written in Thai by the service; the example above is translated.

- With `use_ai=true`, `images` only lists photos that Gemini described. The ones it couldn't are in
  `failed_images` with the reason.
- `n_images` counts the route's photos that could be opened. Files that aren't readable images are
  skipped when they're uploaded and mentioned in `warnings`.
- A route with `status: "failed"` has the reason in `error` and no segments.

Results are kept for 15 minutes after the job last changed (`JOB_TTL_S`).

### Re-segmenting without Gemini

Thresholds usually need tuning for a new area. Instead of uploading again, send the `routes` from a
result back with different thresholds. This is instant and free:

```bash
curl -s -H "X-API-Key: $API_KEY" localhost:8000/jobs/8fc2f5af7581 \
  | jq '{params: {min_segment_m: 10}, routes: .result.routes}' \
  | curl -s -H "X-API-Key: $API_KEY" -H 'Content-Type: application/json' \
      -X POST localhost:8000/segment/from-features -d @-
```

The response has the same shape as `result`.

### Errors

| Status | When |
|---|---|
| 400 | No photos in the request, or a route name with characters that aren't allowed |
| 401 | Missing or wrong `X-API-Key` |
| 404 | Unknown job, or it expired |
| 411 | No `Content-Length` header |
| 413 | Too many photos or routes, a photo over `MAX_IMAGE_MB`, or a request over `MAX_REQUEST_MB` |
| 422 | Invalid thresholds or query parameters, or `callback_url`'s host isn't in `CALLBACK_ALLOWED_HOSTS` |
| 429 | `MAX_QUEUED_JOBS` jobs are already queued or running. Retry after the `Retry-After` header. |
| 503 | Redis is set in `REDIS_URL` but can't be reached |

## How it works

### Order of photos

Distances are measured between consecutive photos, so the order matters. With `order=auto` the
service uses the first of these that covers every photo in the route:

1. The order in `<route>.manifest` (the array order, or `seq` if the records have it)
2. The time the photo was taken, from EXIF, if every photo has one and no two are the same
3. The file name, sorted the way people sort (`2.jpg` before `10.jpg`)

`order=upload` keeps the order you sent the files in. `order=filename` and `order=timestamp` force
one source. Month-level dates (from a manifest or a file name) are never used for ordering, because
every photo in a route usually has the same one.

The result tells you which source was used in `order_source`, and each photo's position in `seq`.

### Where each photo was taken

For each photo, the coordinates come from the first of:

1. GPS in the photo's EXIF
2. `lat` and `lng` in `<route>.manifest`: `[{"file": "0001.jpg", "lat": 13.7, "lng": 100.5, "date": "2025-12"}]`
3. The file name, if it looks like `0001_2025-12_13.749199_100.531266_h188.jpg` (sequence, month, lat, lon, heading)

Photos with no coordinates are placed between their neighbours. A route needs at least two photos
with real coordinates; otherwise it fails, because every distance would be zero. If you know roughly
how far apart the photos were taken, pass `spacing_m` and the service uses that instead.

### Where segments are cut

The service walks the route photo by photo and starts a new segment when:

- **A landmark appears**: an intersection, turn, bridge, alley entrance, bus stop or canal edge. Several
  photos in a row of the same landmark count as one.
- **The surroundings change**: shade or sky view differs from the average of the previous three
  photos by `SHADE_DELTA_THRESHOLD` or more, or at least `SEGMENT_SIGNAL_MIN` of path width, boundary,
  surface, drainage, land use and risk pattern change at once.
- **The segment gets too long**: `MAX_SEGMENT_M` without any other cut.

A cut for a landmark or a change is skipped if the current segment is shorter than `MIN_SEGMENT_M`,
so noisy labels don't produce one-photo segments.

Segments are named after what stands out: the landmark if there is one, otherwise
`flood_prone`, `shaded_treeline`, `open_exposed`, `market`, `narrow_alley`, or the main surface type.
With `use_ai=false` they are named `by_distance`.

## Tuning

Start with the defaults, look at the result, and adjust with `/segment/from-features`:

- Too many small segments: raise `shade_delta_threshold`, `segment_signal_min` or `min_segment_m`.
- Segments too long: lower them, or lower `max_segment_m`.

Once you're happy, put the values in `.env` so they become the defaults.

If the features themselves look wrong (shade values that don't match the photo, for instance), edit
the prompt in [heat_pipeline/prompts/feature_extraction.md](heat_pipeline/prompts/feature_extraction.md).
No code change is needed. Changing the prompt also invalidates cached answers. `VISION_PROMPT_FILE`
can point to a prompt file of your own.

## Taking the photos

The result can only be as good as the photos.

1. Turn on location before you start, so the photos carry GPS.
2. Take a photo every 10 to 20 metres, at eye level, facing the direction you walk.
3. Take an extra photo at every landmark: junctions, bridges, alley entrances, bus stops.
4. Walk one way. If you need to turn back, finish the route and start a new one.
5. Send the original files. Chat apps like LINE strip the GPS from photos.

## Development

```bash
uv run pytest
```

Tests use a fake Gemini client, so they need no key. Two tests run against a real Redis only when
`REDIS_URL` is set; CI runs them with a Redis service. GitHub Actions runs the whole suite on every
pull request to `develop` and `main`.

```
heat_pipeline/
├── config.py        settings from .env
├── models/          domain types (ImageRecord, Segment, SegmentParams) and API schemas
├── repositories/    job store and feature cache, each with a memory and a Redis backend
├── services/        ingest, vision (Gemini), segmentation, analysis (ties them together), jobs
├── prompts/         the Gemini prompt
└── api/             FastAPI app, routes, API key check
```

The API layer only parses requests and formats responses; the logic lives in `services/`.

### Limits worth knowing

- With the memory backend, run a single worker. Jobs and the cache disappear on restart.
- `MAX_QUEUED_JOBS` is counted per process.
- While parsing an upload, the web framework spools files over 1 MB to a temporary file and deletes
  it straight after. Nothing else touches the disk.
