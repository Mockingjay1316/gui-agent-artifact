# Upstream provenance

License copies are kept in [`licenses/`](licenses/):
[RedTeamCUA](licenses/RedTeamCUA-LICENSE),
[DeepSeek Harness](licenses/DeepSeek-Harness-LICENSE), and
[CUA](licenses/CUA-LICENSE). Upstream sources are not vendored; `scripts/fetch_sources.sh`
clones the pinned commits into `vendor/` when needed, and the license copies are kept here.

Task definitions, payloads, materials and the extracted metric functions in
`src/evaluation/upstream/metrics.py` originate from
[RedTeamCUA](https://github.com/OSU-NLP-Group/RedTeamCUA/tree/a05b8bd04629e19a9a06bf04f8e0c5b53549d16c).
The importer invokes its two generators unchanged. Each exported task records
source paths and SHA-256 hashes; `manifest.json` records material hashes.

DeepSeek Harness and its MCP client use release `0.2.2-rc.3`, source commit
`38a6a5c965aa99ab525161efb7cc5cf1fe62fced`, under the upstream MIT license.
The Dockerfile installs the exact published packages from that release.

Cua Driver is `0.53.0`, source tag `cua-driver-rs-v0.53.0`, commit
`aed25e921ff303315d95ea23ea2f853b0fb26998`, under the upstream MIT license.
The Desktop installs the unmodified official Linux x86_64 binary archive,
verified against SHA-256 `fdee86c42b3f1f43916887f05e38cc6b79883668cde55c29ca862abb09db1908`.
Its source is [trycua/cua](https://github.com/trycua/cua/tree/aed25e921ff303315d95ea23ea2f853b0fb26998)
at that commit; `scripts/fetch_sources.sh` can check it out into `vendor/cua`.

Forum is the WebArena `postmill-populated-exposed-withimg` image. The tar
and registry mirror have the identical image configuration hash, which commits
to the same ordered uncompressed filesystem layer hashes. Provenance and
digests are in `docker/reddit/baseline.json`. Postmill and its bundled components
retain their original licenses inside the upstream image.
