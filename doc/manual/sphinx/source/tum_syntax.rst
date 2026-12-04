TUM file syntax
================

*testium* is a python-based tool which uses a ``YAML`` based description file to operate tests: the TUM file.

The description of tests is based on the definition of test sequences. There is a main ``YAML`` element which is the *testium* tool entry point.

All other steps are listed in the step list of the main. Some steps, such as loop or console items, are themselves lists of steps.

In ``YAML``, nesting is expressed by indentation.

``YAML`` language auto detects data type so that it is not necessary to cast the element type explicitly. See `YAML home page <https://yaml.org/>`_ for further information on the language.

The example below shows a basic implementation of the TUM description file:

.. code-block:: yaml
    :caption: main test file

    main:
        name: Test example
        steps:
            - test_item1:
                name: test_1
            - loop :
                name: test cycle
                iterator: 5
                steps:
                    - test_item:
                        name: test_2
                    - test_item:
                        name: test_3

The optional ``version`` attribute of ``main`` gives the version of the test:

.. code-block:: yaml

    main:
        name: Test example
        version: "1.4"
        steps:
            [...]

* The value is written to the report header, with the ``main_version`` key.
* It is readable during the test run with ``$(main_version)``.

.. _sec_configuration_files:

Configuration files
--------------------

A configuration file can be specified in the `.tum` file or by the command line.
This configuration file is optional and must be a YAML file.

The configuration files must have the `.yaml` or `.yml` file name extension.

During the test script loading process, the values defined in these configuration files
are added to the global variables and are then accessible from the test items and scripts
(cf. :ref:`global variables<sec_global_variables>`).

The parameter file can be specified in the `.tum` file root:

.. code-block:: yaml
    :caption: configuration files definition in the main `.tum` test file

    config_file:
        - config1.yaml
        - config2.yaml

    main:
        name: Test example
        [...]

.. code-block:: yaml
    :caption: example of configuration file: param.yaml

    parameter1: value1
    parameter2: 1234
    parameter3: <| 12.34 * 2 |>
    parameter4:
        - $(parameter1)
        - $(parameter3)
    parameter5:
        sub_param1: sub_value1
        sub_param2: $(parameter4)

If nothing is specified, the ``param.yaml`` and ``param.yml`` files are
automatically loaded, in that order, if present in the test directory.

Files loading
^^^^^^^^^^^^^^^^^^

The configuration file variables are added to the global variables at
load time and stored as declared: ``$( )`` and ``<| |>`` in their
values are resolved when the value is used. In the example above,
``parameter4`` follows a later redefinition of ``parameter1``. The
variables are accessible from TUM test files and from
:ref:`python<sec_py_func_item>`, :ref:`lua<sec_lua_func_item>` and
:ref:`tcl<sec_tcl_func_item>` function test items.

The resolution rules are detailed in
:ref:`when values are resolved<sec_resolution_time>`.

.. _sec_global_variables:

Global variables
-------------------

The global variables feature lets test items and test scripts access a shared,
global variables database.

The global variables dataset is populated from various sources:

* the :ref:`command line<sec_option_define>`,
* :ref:`built-in values<sec_global_variables_builtin>`,
* the :ref:`configuration files<sec_configuration_files>`,
* some test items results,
* the :ref:`helper library API<sec_global_variables_helpers>`, accessible from python scripts.

These global variables are used for variable expansion in scripts (see :ref:`variables expansion<sec_variable_expansion>`).

Another possible usage of the global variables is to share persistent data between test steps.

A library allowing python functions to access global variables is available from the
python scripts. See details in section :ref:`helper library<sec_python_helper_library>`.

Besides the values from the default `param.yaml` or defined configuration files,
the global variables also contain

* built-in specific value (see :ref:`below<sec_global_variables_builtin>`),
* values returned by test items.

.. _sec_global_variables_builtin:

Built-in values
^^^^^^^^^^^^^^^^^^^

The following keys are automatically accessible through the testium
library API (see :ref:`helper library<sec_python_helper_library>`)

* ``test_directory``: the absolute path of the directory of the main .tum file,
* ``test_main_file``: the main .tum file,
* ``os``: the name of the platform which is used. Can be Linux or Windows,
* ``host_name``: The name of the host on which testium is running,
* ``home``: home directory of the current user,
* ``testrun_date``: The date when the test has started (as a string) in
  format YYYY-MM-DD,
* ``testrun_time``: The time when the test has started (as a string) in
  format HH:MM:SS,
* ``test_name``: the ``name`` attribute of the ``main`` section (``Unnamed``
  when it is not set),
* ``testium_version``: the version of *testium* (release version, or the
  git revision when running from a source checkout),
* ``testium_path``: the directory of the *testium* installation,
* ``config_files``: the list of the configuration files loaded for this
  test (see :ref:`configuration files<sec_configuration_files>`),
* ``main_version``: the ``version`` attribute of ``main``, when set,
* ``test_version``: the git revision of the test directory (a
  ``Warning`` string when the directory is not under version control),
* ``test_modifs``: the modified and untracked files of the test directory
  (a ``Warning`` string when the directory is not under version control),
* ``start_test_date``: the date and time when the test has started (as a
  Python ``datetime`` object; ``testrun_date`` and ``testrun_time`` are
  its string representations),
* ``test_outputs``: list of the paths of the test log and test report (if any),
* ``last_step_result``: test result of the last step (see :ref:`sec_item_common`),
* ``ts_start_<item_name>``: timestamp at the start of test item execution (see :ref:`sec_item_common`),
* ``ts_end_<item_name>``: timestamp at the end of test item execution (see :ref:`sec_item_common`),
* ``ts_duration_<item_name>``: duration of test item execution in seconds (see :ref:`sec_item_common`),
* ``cn_<test_name>``: console test item result (see section :ref:`sec_console_test_item`),
* ``pfn_<item_name>``: py_func test item result (see section :ref:`sec_py_func_item`),
* ``lfn_<item_name>``: lua_func test item result (see section :ref:`sec_lua_func_item`),
* ``tfn_<item_name>``: tcl_func test item result (see section :ref:`sec_tcl_func_item`),
* ``cs_<test_name>``: dialog_choices test item result (see section :ref:`sec_dialog_choices_test_item`),
* ``loop_param``: loop iterator (available from within a loop item,
  see :ref:`sec_loop_item`),
* ``loop_index``: loop index (available from within a loop item, see
  :ref:`sec_loop_item`),
* ``loop_count``: loop number (available from within a loop item, see
  :ref:`sec_loop_item`). If the loop is infinite, its value is the Python
  constant ``inf``.

Debug mode
^^^^^^^^^^^^^^^^^^^

The ``test_debug`` global variable enables the verbose debug output. It
can be set from the Debug button of the Run toolbar, a configuration
file (``test_debug: True``) or the command line (``-d test_debug``).
See :ref:`Debugging your tests<sec_debugging>`.

Test items entries
^^^^^^^^^^^^^^^^^^^^

All test items attributes can be global variable entries;
when a value is written as ``$(<name>)``, the name is looked up in the
global variables dataset.

References
^^^^^^^^^^^^^^

If the ``dialog_references`` test item has been included (see
:ref:`dialog_reference test item<sec_dialog_references_test_item>`), the global
dict will contain the result of this test item in the key ``tested_items``.

Dialog values
^^^^^^^^^^^^^^^^

All dialog returned values are inserted in the global variables entries with the
key value being the test item name attribute (see :ref:`dialog_value test item<sec_dialog_value_test_item>`).

.. _sec_variable_expansion:

Parameter passing, variable expansion and evaluation
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

One rule governs every attribute value:

* ``$( )`` substitutes a variable, everywhere.
* ``<| |>`` evaluates a Python expression, everywhere, and is the only
  thing that evaluates.
* Without markers, a value is a literal (after substitution).
* A boolean attribute (``condition``, ``skipped``, ``no_fail``, ...)
  takes a YAML boolean or a ``<| |>`` expression producing one; any
  other value fails the item with an explicit message.

One of the most useful functionalities for scalability and flexibility of the
.tum files is the ability to expand variables at test runtime.

It is done by replacing any occurrence of ``$(my_global)`` with the content of
the variable in the global variables entries (see :ref:`global variables<sec_global_variables>`).

The variable substitution is recursive and checks all the occurrences of the
``$(x)`` pattern in a string.

It is also possible to evaluate embedded Python expressions when parameters are passed.
It is done by using the ``<| expr |>`` pattern in a string.
`expr` must be a valid Python expression. The modules ``os``, ``re``,
``sys``, ``time``, ``math``, ``json``, ``random`` and ``platform`` are
available in the expression.

To search a multiline value with a regular expression:

.. code-block:: yaml

    - check:
        name: Version line present
        values:
            - <| re.search(r"version:\s+\d+\.\d+", r'''$(out)''', re.M) is not None |>

* ``r'''$(var)'''`` keeps the line breaks of the substituted value.
* Do not put YAML quotes around the line. Backslashes (``\d``, ``\s``)
  then pass through unchanged and the pattern is written as in Python.
* ``re.M`` makes ``^`` and ``$`` match at each line.

A variable holding a Windows path needs the same ``r`` prefix. The
substitution is textual, so ``"$(test_path)"`` becomes
``"C:\Users\..."`` and Python reads ``\U`` as an escape sequence:

.. code-block:: yaml

    - check:
        name: Path contains Lib
        values:
            - <| "Lib" in r"$(test_path)" |>

Below are illustrated simple and more complicated cases of expansion and evaluation depending on
their pattern.

.. code-block:: yaml
    :caption: variables expansion and evaluation

    - let:
        name: Dynamic variables expansion
        key: $(test)_PASS
        values:
            - expanse_select: <|"$(expanse_select)".replace("o", "a")|>
            - expanse_index: $(expanse_index_$(expanse_select))
            - expanse_table: $(expanse_table_$(expanse_select))
            - expanse_eval: <|$(expanse_index) == 1|>

A ``let`` evaluates its values when the item runs and stores the
results. Each pair sees the pairs written above it, as in the example.

.. _sec_resolution_time:

When values are resolved
^^^^^^^^^^^^^^^^^^^^^^^^

.. code-block:: yaml
    :caption: param.yaml

    base_port: 5699
    url: localhost:$(base_port)

.. code-block:: yaml
    :caption: test steps

    - let: {name: Change the port, values: [base_port: 6000]}
    - console:
        name: c
        command: ping $(url)     # url is "localhost:6000" here

* Item attributes and configuration file values are resolved when they
  are used, on every execution.
* A redefinition (``let``, ``-d``, :ref:`API<sec_python_helper_library>`) applies
  to every later use, including values derived from the redefined
  variable, as ``url`` above.
* A ``let`` value is the exception: it is evaluated when the ``let``
  runs and the result is stored. It does not change when its source
  variables change later.
* A variable set to ``null`` is defined: ``$(x)`` expands to ``None``.
* Resolved at load time: item ``name``, ``doc`` and ``skipped``, the
  ``unittest``/``pytest`` ``test_file`` and ``test_method``, file paths
  (configuration files, includes) and the
  :ref:`jinja templates<sec_templates>`.

Test Items
--------------------

All *testium* steps are described in sequence as test items in the step
list of the main test item (and possibly of a loop test item).

TUM file ``main`` item is itself a variant of test item with ``name`` and
step-list attributes.

.. note::

   Each test item declares the parameters it accepts. When a ``.tum`` file
   uses a key the item does not know, *testium* emits a warning listing the
   accepted parameter names (catching typos such as ``param_filee`` for
   ``param_file``); a missing required parameter aborts loading with an
   error pointing at the source ``.tum`` file. Valid existing tests are
   unaffected.



.. toctree::
   :maxdepth: 3
   :caption: Contents:

   test_items/items_common_attributes.rst
   test_items/check_test_item.rst
   test_items/console_test_item.rst
   test_items/data_test_item.rst
   test_items/dialog_choices_test_item.rst
   test_items/dialog_image_test_item.rst
   test_items/dialog_message_test_item.rst
   test_items/dialog_note_test_item.rst
   test_items/dialog_question_test_item.rst
   test_items/dialog_reference_test_item.rst
   test_items/dialog_value_test_item.rst
   test_items/git_test_item.rst
   test_items/group_test_item.rst
   test_items/json-rpc_test_item.rst
   test_items/let_test_item.rst
   test_items/loop_test_item.rst
   test_items/lua_func_test_item.rst
   test_items/parallel_test_item.rst
   test_items/plot_test_item.rst
   test_items/py_func_test_item.rst
   test_items/pytest_test_item.rst
   test_items/report_test_item.rst
   test_items/run_test_item.rst
   test_items/scpi_test_item.rst
   test_items/sleep_test_item.rst
   test_items/tcl_func_test_item.rst
   test_items/unittest_test_item.rst



.. include:: includes.rst

.. include:: templates.rst

.. include:: reports.rst

.. include:: other_features.rst
