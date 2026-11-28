.. _sec_data_test_item:

**data** test item
============================================================

The ``data`` test item records numeric values in a named data set, and
computes statistics on them. A data set has one x axis and named columns
of the same length. It works in batch mode and in the GUI.

.. code-block:: yaml
    :caption: ``data`` test item usage example

    - data:
        name: Supply record
        data_name: supply
        steps:
            - open: {file: $(test_directory)/tmp/supply.csv}

    - loop:
        name: Measurements
        iterator: 60
        steps:
            - py_func:
                name: Read the voltage
                file: bench.py
                func_name: read_voltage
                store_data: supply.vout
            - sleep: {timeout: 1}

    - data:
        name: Supply verdict
        data_name: supply
        steps:
            - stats: {column: vout, compute: min, process_result: "<| $(result) > 4.9 |>"}
            - stats: {column: vout, compute: max, process_result: "<| $(result) < 5.1 |>"}

Attributes
-----------------------

Besides the common test item attributes, the ``data`` test item has specific
attributes:

* ``data_name``: required. Name of the data set. Every ``data`` item using
  the same name shares the same data set.
* ``steps``: the sequence of actions described below.

All the actions support the ``name`` attribute and the common test item
attributes.

A data set is closed automatically at the end of the test run.

In the GUI, a :ref:`plot<sec_plot_item>` can be linked to data sets: it
draws their columns and follows the added rows.

``open`` action
-------------------------

The ``open`` action creates the data set, empty. It must be executed before
any value is added.

.. code-block:: yaml

    - open:

    - open: {file: $(test_directory)/tmp/trace.csv, x_start: -7e-6, x_step: 1e-8}

Parameters, all optional:

* ``file``: CSV file of the data set. Each added row is written to the
  file at once, so the file is complete if the test run is interrupted.
  Without ``file`` the data set is kept in memory only. A relative path
  starts from the test directory. A file left by a previous test run is
  renamed with a ``-N.saved`` suffix.
* ``x_start`` and ``x_step``: abscissas of evenly spaced rows. Row number
  ``i`` is at ``x_start + i * x_step``.

Opening a data set that is already open empties it and writes its file
again from the start.

The CSV file uses the ``;`` separator. Its first column is ``x``.

``add`` action
-------------------------

The ``add`` action adds rows to the data set. Its keys are the column
names.

.. code-block:: yaml

    # one row
    - add: {vout: $(voltage), iout: $(current)}

    # one row per element of the list
    - add: {ch1: $(samples)}

Rules:

* A number adds one row. A list of numbers adds one row per element.
* The values must be finite numbers: not-a-number and infinities are
  refused.
* The first ``add`` defines the columns. Every later ``add`` must give
  the same columns.
* All the columns of one ``add`` must have the same length.
* A column cannot have the name of a common test item attribute.

The abscissa of an added row is:

* the value given with the ``x`` key, when present;
* ``x_start + i * x_step``, when the data set was opened with them;
* the time elapsed since the first row, in seconds, when a number is
  added;
* the row number, when a list is added.

The ``x`` key must be given on every ``add`` of a data set, or on none.

.. code-block:: yaml
    :caption: a data set computed from another one, with the same abscissas

    - add:
        x: $(supply.x)
        power: "<| [v * i for v, i in zip($(supply.vout), $(supply.iout))] |>"

``stats`` action
-------------------------

The ``stats`` action computes statistics on the data set. Its result is
used with ``process_result``, ``expected_result`` and ``store_result``.

.. code-block:: yaml

    - stats: {column: vout, compute: mean, store_result: vout_mean}

    - stats:
        column: vout
        compute: [min, max]
        process_result: "<| $(result)['max'] - $(result)['min'] < 0.2 |>"

Parameters, all optional:

* ``column``: the column to compute on. ``x`` is accepted. Without
  ``column``, the result is a dictionary with one entry per column.
* ``compute``: a statistic name, or a list of names, among ``count``,
  ``sum``, ``min``, ``max``, ``mean``, ``std``, ``first`` and ``last``.
  ``std`` is the population standard deviation.

The result depends on ``compute``:

* one name: the result is the number;
* a list of names: the result is a dictionary limited to these names;
* no ``compute``: the result is a dictionary with every statistic.

.. _sec_data_variable:

Reading a data set
-------------------------

An open data set is read like a global variable:

.. table:: data set access
    :widths: 30, 70

    +----------------------+----------------------------------------------+
    | **Variable**         | **Value**                                    |
    +----------------------+----------------------------------------------+
    | ``$(supply.vout)``   | list of the values of the column             |
    +----------------------+----------------------------------------------+
    | ``$(supply.x)``      | list of the abscissas                        |
    +----------------------+----------------------------------------------+
    | ``$(supply)``        | dictionary of the lists, ``x`` included      |
    +----------------------+----------------------------------------------+

.. code-block:: yaml

    - check:
        values:
            - <| max($(trace.ch1)[100:200]) < 1.0 |>

    - py_func:
        file: analyse.py
        func_name: rise_time
        param: [$(trace.x), $(trace.ch1)]

Notes:

* A global variable with the same name hides the data set.
* A data set is read-only this way. Values are added with the ``add``
  action, the ``store_data`` attribute or ``tm.add_data``.
* In a ``<| |>`` expression the list is copied as text. This is slow
  for a large data set: use ``stats`` or a script instead.
* A script reads a data set with ``tm.gd("supply")``. The values are
  then not printed in the test log, unlike values passed with ``param``.
