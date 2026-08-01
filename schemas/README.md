# Versioned data contracts

The JSON files in this directory are language-neutral contract summaries. Python builds
the corresponding Arrow schemas in `quant.data.schemas`; C++ readers introduced in M3
must use the same field names, precision and nullability.

Breaking changes create a new major-version directory. Published data keeps the schema
version recorded in its immutable manifest.
