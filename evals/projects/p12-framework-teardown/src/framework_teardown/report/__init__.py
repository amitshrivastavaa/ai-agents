"""The publication: a Markdown report and SVG figures, generated only from a study.

Nothing in the report is typed by hand. Every number comes from the stored study, and
every hypothesis links to example trajectories with the command that replays them.
``write_report`` is what ``framework-teardown reproduce`` and ``report`` call.
"""

from framework_teardown.report.render import build_figures, render_markdown, write_report

__all__ = ["build_figures", "render_markdown", "write_report"]
