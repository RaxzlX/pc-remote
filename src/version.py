"""
Single source of truth for the app's version.

The release workflow refuses to publish a tag that does not match this, and
the build stamps it into the exe's file properties and the installer.
"""

__version__ = "1.0.0"


def display(v=None):
    """How a version is shown to people: 1.0.0 -> 1.0, 1.2.0 -> 1.2, 1.2.3 stays."""
    v = v or __version__
    return v[:-2] if v.count(".") == 2 and v.endswith(".0") else v


DISPLAY = display()

# GitHub repository the updater reads Releases from ("owner/name").
REPO = "RaxzlX/pc-remote"

# The one official place to get PC Remote, shown in the app.
REPO_URL = "https://github.com/%s" % REPO
