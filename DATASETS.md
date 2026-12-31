# Datasets

`datasets/registry.yaml` is the authoritative list, with addresses, licences and credits.
Downloads are checked against `datasets/checksums.json` and are not part of this repository.

```sh
python datasets/fetch.py list
python datasets/fetch.py get --demo dresden     # or bridge (2 MB), change (254 MB)
python datasets/load_demo.py dresden --email you@example.org
```

| Demo | Data | Licence | What is synthetic |
|---|---|---|---|
| `dresden` | Terrain DGM1, surface DOM1, orthophoto DOP20 (20 cm, 19 March 2024) and LoD2 buildings of central Dresden, 2 x 2 km, GeoSN | dl-de/by-2-0 | The inspection, defect and task |
| `photomesh` | Bunker LO36 near Ústí nad Labem, textured mesh from about 700 photos, by matousekfoto | CC BY 4.0 | Direction and height. The author gives the position but no scale, so do not measure in it |
| `splats` | Building facade as Gaussian splats and points (GSPB 07), by Luigi Barazzetti, Politecnico di Milano | CC BY 4.0 | The position. Only the shape is real |
| `bridge` | Infra-Bridge IFC sample, buildingSMART | CC BY 4.0 | Location, inspection, defects, tasks. It is a design example, not a real bridge |
| `change` | AHN3 and AHN5 laser scans south of Delft, 250 m window | Public domain and CC BY 4.0 | Day and month of the surveys are placeholders |
| `yard` | `datasets/make_synthetic.py` | Apache-2.0 | Everything, with exactly known changes |

Datasets of different places are never combined into one asset.

## Results seen

- `dresden`: 1,523 buildings registered as assets.
- `dresden`: drawn ground heights differ from the DGM1 file by 5 to 14 mm at three checked places.
- `photomesh`: 743,207 triangles in 31 tiles on 5 levels, about 0.8 cm per texture pixel.
- `splats`: 642,575 splats in 28 tiles.
- `change`: 44.7 % of the 2023 points lie more than 0.54 m from the older surface. A separate
  nearest-neighbour calculation outside the application gave 45.7 %. The median ground height
  differs by 0.02 m, so the two surveys share the same height reference. The older scan has no
  building points and the newer one has 68,062: the area was built up in between.
- `yard`: stockpile growth measured as 1,214.7 m³, exact value 1,214.7 m³.

## Bundled map

`dresden-streets.pmtiles` is an extract of the Protomaps build of 30 December 2026, © OpenStreetMap
contributors, ODbL. It covers only the surroundings of the Dresden demo.

## Considered but not used

Listed under `candidates` in the registry with the reason: unclear or non-commercial licence, no
licence at all, or an unsupported format. Licences marked "Not verified" must be checked before use.
