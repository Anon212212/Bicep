"""Landing Zone Designer – core library (no GUI dependencies).

model       configuration model mirroring the main.bicep parameters
catalog     regions, sizes and presets offered in the GUI
validation  checks that mirror (and extend) lib/validation.bicep
bicepparam  renders environments/<env>.bicepparam for main.bicep
compliance  WAF / NIS2 / DORA control catalogue, evaluation and enforcement
diagram     live architecture diagram (SVG and editable draw.io)
hld         high-level design import: template parser, interpretation, traceability
hld_ai      free-form HLD extraction with the Claude API (optional)
deploy      plan / deploy from the designer, or propose and dispatch through the pipeline
journal     append-only deployment journal
asbuilt     the as-built (or design) document, Markdown and Word
"""

__version__ = "0.1.0"
