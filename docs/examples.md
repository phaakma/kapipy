# Example scripts  

The [examples folder](https://github.com/phaakma/kapipy/tree/main/examples) in the repository holds two complete scripts:

- **linz_export**: exports LINZ and Stats NZ layers, cropped to a region, into ArcGIS feature classes.
- **linz_changesets**: downloads LINZ layers into ArcGIS feature classes and keeps them up to date with changesets.

Each folder has a `config.example.yaml`. Copy it and replace the placeholder values with your own.

## Keep a copy of NZ Primary Parcels for your district up to date  
A common workflow for NZ district councils is to download a copy of the NZ Primary Parcels for their district, and then keep it up to date with changesets.  
The approach here is split into two parts:

- A manual step to download the initial data and prepare it as the target for the next step.  
- A step that downloads and applies changesets, intended to be scheduled and run automatically.  

### Download data for district  

```python
from kapipy.gis import GISK  
import zipfile
import pandas as pd
from arcgis.features import GeoAccessor, GeoSeriesAccessor

# Connect to LINZ   
linz = GISK(name="linz", api_key=api_key)

# Load in extent shape file  
district_extent = r"c:/data/district_boundary.shp"
district_extent_sdf = pd.DataFrame.spatial.from_featureclass(district_extent)

# Download the primary parcels data  
nz_primary_parcels_layer_id = "50772"  
itm = linz.content.get(nz_primary_parcels_layer_id)
job = itm.export(
    export_format="geodatabase",
    out_sr=2193,
    extent=district_extent_sdf,
    )
result = job.download(folder=r"c:/data/linz")

with zipfile.ZipFile(result.file_path, 'r') as zip_ref:
    zip_ref.extractall()
```

An export cropped by `extent` returns every feature that intersects the extent, so features that cross the boundary are included whole. To keep only the features inside your district, select them against the boundary after extraction (for example with the ArcGIS Pro *Select Layer By Location* tool).

### Download and apply changesets  

Pass `from_time="AUDIT_MANAGER"` to `query()` to fetch only the changes since the last successful, uncapped query of the layer with the same filter, then apply them to the target feature class with `apply_changes`. The first run, with no such query recorded, returns every feature; so does the first run after upgrading to 0.5. An export is not a baseline either: to start from the download above without a full WFS query, see [Starting from an export](changesets.md#starting-from-an-export).

```python
from kapipy.gis import GISK
from kapipy.helpers import apply_changes

linz = GISK(name="linz", api_key=api_key)
linz.audit.enable_auditing(folder=r"c:/data/linz/audit")

itm = linz.content.get("50772")
response = itm.query(
    from_time="AUDIT_MANAGER",
    out_sr=2193,
    bbox_geometry=district_extent_sdf,
)

target_fc = r"c:/data/linz/parcels.gdb/NZ_Primary_Parcels"
if response.is_changeset:
    id_field = itm.data.primary_key_fields[0]
    result = apply_changes(response.sdf, target_fc, id_field=id_field)
    print(result)  # ApplyChangesResult(inserted=..., updated=..., deleted=...)
else:
    response.sdf.spatial.to_featureclass(location=target_fc)
```

`apply_changes` needs arcpy (ArcGIS Pro or ArcGIS Enterprise). It takes a spatially enabled DataFrame with a `__change__` column, such as `response.sdf` from a changeset, and returns the counts of rows inserted, updated and deleted. It raises `ImportError` without arcpy and `ValueError` if the target feature class does not exist; create it first, for example with the full download above.

The **linz_changesets** example wraps this in a scheduled script with logging and a crop feature. See its `readme.md` for set-up and Windows Task Scheduler instructions.
