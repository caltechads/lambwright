.. _runbook__post_cookiecutter_steps:

Post-cookiecutter Steps
=======================

After the cookiecutter hook finishes, the generated project should already have:

- ``graphify-out/`` created via ``make graphify-bare``
- ``.venv/`` created with dependencies installed
- tests passing via ``pytest``
- docs normalized via ``rstbuddy``
- a local git repository with an initial commit and ``0.1.0`` tag


When you are ready to publish upstream
--------------------------------------

Run the following commands from the project root:

.. code-block:: shell

    make create-bitbucket-repo
    git push -u --tags origin master

``make create-bitbucket-repo`` will:

- create the upstream Bitbucket repository in ``caltech-imss-ads``
- create the Slack push webhook
- point local ``origin`` at ``git@bitbucket.org:caltech-imss-ads/lambwright.git``


Additional setup
----------------

After the initial push:

1. Register the project in the ``IMSS ADS Documentation`` access.caltech application.
2. Run the Terraform in ``terraform/common`` to create the CodePipeline resources.

For the Terraform and ``IMSS ADS Documentation`` setup details, see:

``/Users/cmalek/src/workspace/ads-django-cookiecutter/README.md``
