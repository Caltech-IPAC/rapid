# Configuration file for the Sphinx documentation builder.
#
# This file only contains a selection of the most common options. For a full
# list see the documentation:
# https://www.sphinx-doc.org/en/master/usage/configuration.html

# -- Path setup --------------------------------------------------------------

# If extensions (or modules to document with autodoc) are in another directory,
# add these directories to sys.path here. If the directory is relative to the
# documentation root, use os.path.abspath to make it absolute, like shown here.
#
# import os
# import sys
# sys.path.insert(0, os.path.abspath('.'))
import os
import sys

import sphinx_rtd_theme

# -- Generated content --------------------------------------------------------

# Regenerate the alert-schema parameter tables (prod/alert_params.inc,
# included by prod/products.rst) from alerts/param_registry.py on every
# build, so the documented schema cannot drift from the code.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gen_alert_params import write_alert_params, VERSION as ALERT_SCHEMA_VERSION

write_alert_params()

# Makes |alert_schema_version| usable as a substitution in any .rst file.
rst_epilog = f"""
.. |alert_schema_version| replace:: {ALERT_SCHEMA_VERSION}
"""

# Shown at the top of every page: where the documentation is moving.
rst_prolog = """
.. attention::

   RAPID's documentation is moving to https://roman-rapid.readthedocs.io/.
   These pages describe the original pipeline on the ``dev`` branch.

"""

# -- Project information -----------------------------------------------------

project = 'Caltech-IPAC-RAPID'
copyright = '2026, Ben Rusholme, Schuyler Van Dyk, Mansi Kasliwal, Lin Yan, Ashish Mahabal, Roberta Paladini, Joe Masiero, Jacob Jencson, Amalia Rivera, Ryan Lau, Emily Everetts, Azalee Bostroem, and Russ Laher'
author = 'Ben Rusholme, Schuyler Van Dyk, Mansi Kasliwal, Lin Yan, Ashish Mahabal, Roberta Paladini, Joe Masiero, Jacob Jencson, Amalia Rivera, Ryan Lau, Emily Everetts, Azalee Bostroem, and Russ Laher'

# The full version, including alpha/beta/rc tags
release = '0.1'


# -- General configuration ---------------------------------------------------

# Add any Sphinx extension module names here, as strings. They can be
# extensions coming with Sphinx (named 'sphinx.ext.*') or your custom
# ones.
extensions = [
    'sphinx_rtd_theme',
    'sphinx.ext.intersphinx',
#    'sphinx.ext.imgmath',
    'sphinx.ext.mathjax',
    'sphinx.ext.viewcode',
    'sphinx.ext.githubpages',
    'sphinx_last_updated_by_git',
]

# Per-page "Last updated" footer date, taken from the last git commit that
# touched each page's .rst source (sphinx_last_updated_by_git), rather than
# the build date.
html_last_updated_fmt = '%b %d, %Y'

# The generated alert-schema include is untracked and rewritten every build;
# without this, its timestamp would drag products.rst's date to "today".
git_exclude_patterns = ['prod/alert_params.inc']

# Add any paths that contain templates here, relative to this directory.
templates_path = ['_templates']

# List of patterns, relative to source directory, that match files and
# directories to ignore when looking for source files.
# This pattern also affects html_static_path and html_extra_path.
exclude_patterns = []

# The name of the Pygments (syntax highlighting) style to use.
pygments_style = 'sphinx'

# -- Options for HTML output -------------------------------------------------

# The theme to use for HTML and HTML Help pages.  See the documentation for
# a list of builtin themes.
#
#html_theme = 'alabaster'
html_theme = 'sphinx_rtd_theme'
#html_theme = 'classic'

# Add any paths that contain custom static files (such as style sheets) here,
# relative to this directory. They are copied after the builtin static files,
# so a file named "default.css" will overwrite the builtin "default.css".
html_static_path = ['_static']
html_css_files = [
    'css/custom.css',
]
