"""Landing Zone Designer – core library (no GUI dependencies).

model       configuration model mirroring the main.bicep parameters
catalog     regions, sizes and presets offered in the GUI
validation  checks that mirror (and extend) lib/validation.bicep
bicepparam  renders environments/<env>.bicepparam for main.bicep
compliance  WAF / NIS2 / DORA control catalogue, evaluation and enforcement
diagram     live architecture diagram (SVG and editable draw.io)
"""

__version__ = "0.1.0"
