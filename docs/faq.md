# Frequently Asked Questions  

## Is this a comprehensive python wrapper for the Koordinates API?  
No. The focus here is primarily on extracting data easily, and it is unlikely to ever move beyond data exploration and export. The project is young, and even within the that narrow scope there is more can be done. At the time of writing, only Vector and Table datasets are implemented, as it felt like those are the core datasets that might require regular downloading.

## How do I get an API key?  
LINZ, Stats NZ and LRIS all have sign up pages. They should be a common Koordinates login, but you need to generate separate API keys from each site separately.  
Remember to manually grant the necessary scopes to the api key to perform the various functions.  

## How do I report bugs or provide feedback?  
The recommended way is via the [GitHub issues page](https://github.com/phaakma/kapipy/issues).  .  

## Will it work with other Koordinates data portals?  
Probably? Maybe? Not sure. Try it and provide feedback if it doesn't! The focus during development is purely on LINZ, Stats NZ and LRIS, so those are the only ones that have been tested.  

## Can I download the entire NZ Primary Parcels layer using the query method?  
Yes. But maybe don't? 
For context, the NZ Primary Parcels layer is approx 2.7M polygons (The NZ Parcels layer is even bigger at over five million records!). The query method uses the WFS endpoint, and would have to make over 250 requests to download the data. That seems to be just asking for a network or connection error of some sort to cut you off halfway through.  
Instead, consider using the **export** method first to generate and download large datasets as a single zip file, and then use the **query** method to retrieve small changesets and apply those. An export is not a changeset baseline, so start the changesets from the export's time; see [Starting from an export](changesets.md#starting-from-an-export).  
