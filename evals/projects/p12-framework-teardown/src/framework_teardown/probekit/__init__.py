"""Framework-agnostic probes: standard library only.

This package is imported both by the study (which depends on evalkit) and by the
worker that runs inside each framework version's own environment, where only the
framework under study is installed. It must therefore import nothing outside the
standard library.
"""
