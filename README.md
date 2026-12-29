# Timeline video

Turn a Google Maps Timeline export into vertical map videos. The yearly cuts use a wide, steady camera between cities and show street detail for Helsinki and Antwerp. The globe cut shows country-to-country trips on a rotating satellite globe.

## Quick start

1. Put `timeline.json` or `Timeline.json` next to this README. Use a Google Maps Timeline export that contains `semanticSegments`.
2. From this folder, run:

   ```bash
   ./run.sh
   ```

   The first run creates a virtual environment and installs pinned dependencies. Use Bash and Python 3.8–3.12 with `venv`. On Debian/Ubuntu, install the matching `python3-venv` package if needed. The encoder uses FFmpeg on your PATH or the binary packaged with `imageio-ffmpeg`.

Prefer Docker? With Docker running, use `./run-docker.sh` in the same folder. It builds the image and renders locally with network access disabled during rendering.

The default command writes the latest year’s Detailed and Intercity MP4s to `output/`. Each run reads the input directly, so you can replace it with next year’s export and run the same command again. Use `--overwrite` when re-exporting a year you already rendered.

## Country globe

```bash
./run.sh --cut globe
```

This renders `output/country-travels-globe.mp4` from the entire export. Countries, flags, and blue arcs show the trips in order. The timing is stylized and the video has no dates, city labels, or timers. Use `--year 2027` to limit the records, `--duration 58` to set the video length in seconds, or `--audio my-soundtrack.wav` to add a soundtrack you provide.

## Examples

```bash
./run.sh --year 2027 --cut intercity
./run.sh --cut helsinki
./run.sh --year 2026 --year 2027 --cut helsinki
./run.sh --timeline my-export.json --audio my-soundtrack.wav --overwrite
```

Both launchers accept the same options. The Helsinki cut combines local routes across all available years by default. Videos are silent unless you pass a local soundtrack. Use `--timezone` to change the on-screen dates from the default `Europe/Helsinki`. Dashed lines indicate approximate paths.

## GitHub and map credits

Publish this folder by itself. Keep your Timeline export, rendered videos, and personal audio private. The default filenames and output folder are Git-ignored. Check staged files before publishing if you change the output path or use a different audio format.

The bundled global maps are from [Natural Earth](https://www.naturalearthdata.com/about/terms-of-use/). The bundled Helsinki and Antwerp map images contain [OpenStreetMap data © OpenStreetMap contributors](https://www.openstreetmap.org/copyright) from [Geofabrik](https://download.geofabrik.de/), available under the [ODbL](https://opendatacommons.org/licenses/odbl/1-0/). Place names use [GeoNames](https://www.geonames.org/export/) through `geonamescache`. The globe uses [NASA Blue Marble imagery](https://science.nasa.gov/earth/earth-observatory/blue-marble-next-generation/base-topography-bathymetry/) and public-domain [Flagpedia flags](https://flagpedia.net/download). The DejaVu font license is in [assets/fonts/LICENSE.txt](assets/fonts/LICENSE.txt).
