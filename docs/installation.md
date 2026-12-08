# Installation

kapipy installs with only its core dependencies. It returns query results as pandas, GeoPandas or ArcGIS objects, and you choose which of those libraries to install. See [Backends](backends.md) for what each one gives you.

## Choose an install

```bash
pip install kapipy              # core only: .df (pandas) works
pip install kapipy[geopandas]   # adds geopandas>=1.0, for .gdf
pip install kapipy[arcgis]      # adds arcgis>=2.4 and pandas<3.1, for .sdf
```

The `arcgis` extra pins `pandas<3.1` because arcgis 2.4.x does not import with pandas 3.1 or later.

## ArcGIS Pro and ArcGIS Server

Clone the default conda environment and install **plain `pip install kapipy`** into the clone. The clone already has arcgis, pandas and arcpy.

!!! warning
    Do not install `kapipy[arcgis]` into a Pro clone: pip would try to replace the conda-managed arcgis and pandas. Never install anything into the default `arcgispro-py3` environment.

## Check what is available

`kapipy.backends.available()` reports each backend's status without converting any data:

```python
import kapipy.backends

print(kapipy.backends.available())
# {'pandas': 'available', 'geopandas': 'not installed', 'arcgis': 'available'}
```

Each value is `"available"`, `"not installed"` or `"broken: <reason>"`. The call imports every installed backend library, so with arcgis installed it can take several seconds.

`import kapipy` itself imports neither geopandas nor arcgis. A missing library only matters when you ask for its output, and then kapipy raises `BackendUnavailable` with an install hint. See [Errors & logging](errors.md).

## Jupyter notebooks

In a clean environment, also install `ipykernel` to use notebooks, for example in Visual Studio Code.
