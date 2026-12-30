# Roadmap

Done: milestones 1 to 7 (foundation, ingestion, map, assets, analysis, inspection, change) and most
of 8 (formats) and 10 (hardening, documentation).

Next, in this order:

1. S3 storage adapter, then several API servers with a shared request limiter.
2. OGC API Features for datasets and assets.
3. Change analysis in tiles, for clouds that do not fit in memory.
4. Rendered Gaussian splats, once 3D Tiles support for them is stable.
5. OpenDroneMap as an optional container for photo sets.
6. Plug-in interface for detection models, with human review of each finding. Needs a model whose
   licence allows it, and test data to measure its quality.
7. Password reset and invitations by e-mail.
8. OpenTelemetry traces.
