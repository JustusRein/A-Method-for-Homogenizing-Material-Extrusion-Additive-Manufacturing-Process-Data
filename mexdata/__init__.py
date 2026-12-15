"""mexdata: homogenization of material extrusion (MEX) additive manufacturing process data.

Reference implementation for the paper "A Method for Homogenizing Material Extrusion
Additive Manufacturing Process Data" (Rein et al., PLM26).

Building blocks (see the paper, sections 5 and 6):

* ``mexdata.model``        unified information model (plant, process, machine, AM job)
* ``mexdata.extractors``   file-type specific processing scripts (G-code, 3MF, STL, images,
                           time series, logs, configuration files)
* ``mexdata.dictionaries`` asset dictionaries and templates that map asset/slicer specific
                           tags onto a harmonized vocabulary with consistent physical units
* ``mexdata.pipeline``     ingestion pipeline: unified buffer -> extract -> apply dictionary
                           -> store original file, standardized file and compact metadata
* ``mexdata.export``       export of ML-ready datasets (JSON Lines / CSV)
"""

__version__ = "1.0.0"
