========
lambwright
========

.. toctree::
   :maxdepth: 2
   :caption: Getting Started
   :hidden:

   overview/installation
   overview/quickstart

.. toctree::
   :maxdepth: 2
   :caption: User Guide
   :hidden:

   overview/ownership
   overview/usage
   overview/alias_alarms
   overview/secrets
   overview/project_file
   overview/configuration
   overview/faq

.. toctree::
   :maxdepth: 2
   :caption: Architecture
   :hidden:

   adr/*

.. toctree::
   :maxdepth: 2
   :caption: Development
   :hidden:

   runbook/contributing
   runbook/coding_standards
   runbook/post_cookiecutter_steps

.. toctree::
   :maxdepth: 2
   :caption: Reference
   :hidden:

   changelog

Current version is |release|.

``lambwright`` is a Python command-line tool for
__FILL_ME_IN__

Core Features
-------------

lambwright provides the following key features:

**Core Feature 1**
    - **Highlight 1**: Describe a part of feature 1
    - **Highlight 2**: Describe a part of feature 1

**Core Feature 2**
    - **Highlight 1**: Describe a part of feature 2
    - **Highlight 2**: Describe a part of feature 2


What lambwright owns
--------------------

.. important::

   Whatever lambwright manages, lambwright owns, in the same way that Terraform owns
   what it manages. The project file is the one place to change it.

If you change a Function in the AWS Console, with the AWS CLI, or with any other tool,
and the setting is one that lambwright manages, that change lives only until the next
Release. The Release will publish the Version that ``lambwright.yml`` describes, and your
change will be gone. It is not a bug, and lambwright cannot tell a deliberate change from
an accidental one.

Please make the same change in ``lambwright.yml`` yourself, then Release. The Plan
(``lambwright plan``) shows how the live Function differs from the file, so run it before
you Release if you suspect someone has changed something by hand.

If you need a quick fix in an emergency, make it, and then put it in the file straight
afterwards. A change that exists only in AWS is a change the next person cannot see.

See :doc:`/overview/ownership` for what lambwright owns and what Terraform owns.

Getting Started
---------------

To get started with lambwright:

1. **Installation**: Follow the :doc:`/overview/installation` guide
2. **Quick Start**: See the :doc:`/overview/quickstart` guide for basic usage
3. **Usage Guide**: Learn about commands and options in :doc:`/overview/usage`
4. **Configuration**: Learn about the project file in :doc:`/overview/project_file` and the tool's own settings in :doc:`/overview/configuration`
5. **FAQ**: Check the :doc:`/overview/faq` section for common questions and troubleshooting

For developers, see the :doc:`/runbook/contributing`, :doc:`/runbook/coding_standards`, and :doc:`/runbook/post_cookiecutter_steps` guides.

Requirements
------------

- Python 3.11 or later

Common Use Cases
----------------

**Core Use Case 1**
    - Aspect 1
    - Aspect 2

**Core Use Case 2**
    - Aspect 1
    - Aspect 2
