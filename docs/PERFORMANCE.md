# Performance

Measured on 2026-12-30 on a laptop: Intel i7-1165G7 (4 cores), 16 GB RAM, Intel Iris Xe integrated
graphics, Windows 11, Docker Desktop with 8 GB. The worker may use 2 CPUs and 3 GB. The clouds are
synthetic. The browser window is 1440 x 900 and shows both clouds of a pair. One run each, so expect
some variation.

| | Small | Medium | Large |
|---|---|---|---|
| Points per cloud | 206,500 | 1,652,878 | 8,263,929 |
| File (LAZ) | 1.7 MB | 13.3 MB | 66.2 MB |
| Upload and import | 4.4 s | 6.4 s | 33.6 s |
| of which processing | 0.56 s | 4.16 s | 29.72 s |
| Change analysis of two clouds | 2.3 s | 31.53 s | 90.55 s |
| Points compared per cloud | 206,500 | 1,652,878 | 4,000,000 |
| Worker memory, peak | 523 MB | 933 MB | 2,111 MB |
| API: dataset list, median / 95 % | 9.7 / 16.8 ms | 19.3 / 47.3 ms | 13.1 / 17.8 ms |
| 3D view ready | 2.4 s | 1.5 s | 1.4 s |
| Overview: median / slowest 5 % | 30.4 / 24.3 fps | 31.2 / 22.3 fps | 30.9 / 23.3 fps |
| Close up: median / slowest 5 % | 19.9 / 16.4 fps | 13.3 / 11.8 fps | 20.4 / 16.8 fps |
| Close up: points drawn | 271,268 | 1,088,415 | 253,775 |
| Browser script memory | 94 MB | 129 MB | 116 MB |

Central Dresden, 1,523 buildings with terrain: ready after 1.6 s, 36.2 fps in the overview and
32.1 fps close up.

## Reading the numbers

- The browser loads only the tiles it needs, so a larger cloud does not take longer to open.
- Close up on integrated graphics, the frame rate drops to between 13 and 20 fps. Hiding one of two
  surveys or using a smaller point size helps. A dedicated graphics card was not tested.
- Change analysis compares at most 4 million points per cloud. Larger clouds are sampled, and the
  result says so.
- Peak memory includes file cache, so it is an upper bound. At 8 million points it reached 2.1 of
  3 GB. Raise `WORKER_MEMORY` for larger clouds.
- Response times are for one user at a time.

## Measure again

```sh
python datasets/benchmark.py --email you@example.org --out docs/benchmark.json
cd apps/web && node scripts/measure.mjs --gpu --email you@example.org small=<project id> ...
```

Raw results: `benchmark.json` and `benchmark-browser.json`.
