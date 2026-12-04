.. _sec_python_helper_library:

Script helper library
======================

The ``tm`` helper library is used by the scripts called from the
``py_func``, ``lua_func`` and ``tcl_func`` test items. It gives access to
the global variables, the data sets, the consoles and the plots of the
test.

.. code-block:: python
    :caption: Python

    import py_func.tm as tm

    def read_level():
        return tm.gd("level")

.. code-block:: lua
    :caption: Lua

    local tm = require("tm")

    function read_level()
        return tm.gd("level")
    end

.. code-block:: tcl
    :caption: Tcl, nothing to import

    proc read_level {} {
        return [tm::gd level]
    }

A script runs in its own process. A call to the library is sent to
*testium* and waits for its answer. A Python script must not import the
``api`` or ``interpreter`` modules of *testium*.

The functions depend on the language:

.. table:: available functions
    :widths: 46, 18, 18, 18

    +------------------------------------------+----------+--------+--------+
    | **Function**                             |**Python**|**Lua** |**Tcl** |
    +------------------------------------------+----------+--------+--------+
    | ``gd``, ``setgd``, ``delgd``             | yes      | yes    | yes    |
    +------------------------------------------+----------+--------+--------+
    | ``add_data``                             | yes      | yes    | yes    |
    +------------------------------------------+----------+--------+--------+
    | ``console_write``, ``console_writeln``,  | yes      | yes    | yes    |
    | ``console_read``, ``console_read_until`` |          |        |        |
    +------------------------------------------+----------+--------+--------+
    | ``add_plot_values``, ``last_plot_value`` | yes      | no     | no     |
    +------------------------------------------+----------+--------+--------+
    | ``OS``, ``text_mode``, ``get_main_dir``, | yes      | no     | no     |
    | ``timestamp``, ``timestamp_as_sec``,     |          |        |        |
    | ``init_timestamp``                       |          |        |        |
    +------------------------------------------+----------+--------+--------+

In Python and in Lua the arguments are given in order, without their
name. A failed call raises an error in the script.

.. _sec_global_variables_helpers:

Global variables
----------------------------------

.. table:: global variables functions
    :widths: 34, 33, 33

    +----------------------------+--------------------------+---------------------------+
    | **Python**                 | **Lua**                  | **Tcl**                   |
    +----------------------------+--------------------------+---------------------------+
    | ``tm.gd(name)``            | ``tm.gd(name)``          | ``tm::gd name``           |
    +----------------------------+--------------------------+---------------------------+
    | ``tm.gd(name, default)``   | ``tm.gd(name, default)`` | ``tm::gd name default``   |
    +----------------------------+--------------------------+---------------------------+
    | ``tm.setgd(name, value)``  | ``tm.setgd(name, value)``| ``tm::setgd name value``  |
    +----------------------------+--------------------------+---------------------------+
    | ``tm.delgd(name)``         | ``tm.delgd(name)``       | ``tm::delgd name``        |
    +----------------------------+--------------------------+---------------------------+

* ``gd`` returns the value of the variable. A value declared with ``$( )``
  or ``<| |>`` is returned resolved. When the variable does not exist,
  ``gd`` returns ``default``, or nothing (``None``, ``nil``, empty string)
  without ``default``.
* ``gd`` also reads an open :ref:`data set<sec_data_variable>`.
* ``setgd`` creates or changes the variable. The value is visible from the
  test items and from the other scripts.
* ``delgd`` removes the variable.
* Tcl: the value given to ``tm::setgd`` follows the rules of the returned
  values. See :ref:`tcl_func types<sec_tcl_func_types>`.
* Python, with ``context_id``: ``tm.setgd`` also accepts an object that
  cannot be sent to *testium*, such as a connection. It is then kept in
  the process of the context, and read by ``tm.gd`` from the items of the
  same context only.

Data sets
------------------------

Add values to an open :ref:`data set<sec_data_test_item>`:

.. code-block:: python
    :caption: Python

    tm.add_data("supply", {"vout": 5.02, "iout": 0.31})
    tm.add_data("trace", {"ch1": samples})

.. code-block:: lua
    :caption: Lua

    tm.add_data("supply", {vout = 5.02, iout = 0.31})
    tm.add_data("trace", {ch1 = samples})

.. code-block:: tcl
    :caption: Tcl

    tm::add_data supply [tm::dict {vout 5.02 iout 0.31}]
    tm::add_data trace [tm::dict [dict create ch1 [tm::list $samples]]]

* ``add_data(name, values)``: ``name`` is the name of the data set,
  ``values`` gives a number or a list of numbers for each column.
* The call follows the rules of the ``add`` action of the ``data`` item.
* Tcl: ``values`` is a ``tm::dict``, and a list of numbers is a
  ``tm::list``.
* A data set is read with ``gd``: ``tm.gd("supply")`` or
  ``tm.gd("supply.vout")``.

Consoles
------------------------

Write to and read from a console opened by a
:ref:`console<sec_console_test_item>` item. ``name`` is its
``console_name``.

.. table:: console functions
    :widths: 50, 50

    +-------------------------------------------------------+-------------------------------------------+
    | **Python and Lua**                                    | **Tcl**                                   |
    +-------------------------------------------------------+-------------------------------------------+
    | ``tm.console_write(name, text, mute)``                | ``tm::console_write name text ?mute?``    |
    +-------------------------------------------------------+-------------------------------------------+
    | ``tm.console_writeln(name, text, mute)``              | ``tm::console_writeln name text ?mute?``  |
    +-------------------------------------------------------+-------------------------------------------+
    | ``tm.console_read(name, mute)``                       | ``tm::console_read name ?mute?``          |
    +-------------------------------------------------------+-------------------------------------------+
    | ``tm.console_read_until(name, expected, timeout,``    | ``tm::console_read_until name expected``  |
    | ``mute, regex)``                                      | ``timeout ?mute? ?regex?``                |
    +-------------------------------------------------------+-------------------------------------------+

Parameters:

* ``text``: the text to write. ``console_writeln`` appends the line ending
  of the console.
* ``expected``: the expected text, as in the ``read_until`` action. In
  Python and in Lua it can be a list of texts. In Tcl it is one text.
* ``timeout``: the time to wait, in seconds. Required.
* ``mute``: optional boolean, false by default. If true, the text is not
  written to the test log.
* ``regex``: optional boolean, false by default. If true, ``expected`` is
  a regular expression. To set ``regex``, ``mute`` must be given too.

Returned values:

* ``console_write`` and ``console_writeln`` return nothing.
* ``console_read`` returns the text received since the last read, without
  waiting. The text can end in the middle of a line.
* ``console_read_until`` returns two values, ``found`` and ``text``.
  ``found`` is false when the timeout expired. ``text`` is the text read.

.. code-block:: python
    :caption: Python

    tm.console_writeln("dut", "version")
    found, text = tm.console_read_until("dut", "OK", 5)
    text = tm.console_read("dut", True)

.. code-block:: lua
    :caption: Lua: the two values are in a table

    tm.console_writeln("dut", "version")
    local res = tm.console_read_until("dut", "OK", 5)
    local found, text = res[1], res[2]
    text = tm.console_read("dut", true)

.. code-block:: tcl
    :caption: Tcl: the two values are in a list

    tm::console_writeln dut version
    lassign [tm::console_read_until dut OK 5] found text
    set text [tm::console_read dut 1]

Notes:

* The console must be open. Otherwise the call fails.
* A stop request does not interrupt ``console_read_until``: it ends at
  its timeout.
* In a ``parallel`` item, do not read the same console from a script and
  from an item at the same time.
* The consoles are opened and closed by the ``console`` item only.

.. code-block:: python
    :caption: a stream of lines read from a script and added to a data set

    def read_samples(console, data_set):
        for line in tm.console_read(console, True).splitlines():
            tm.add_data(data_set, {"level": float(line)})

Plots
------------------------

Python only. ``name`` is the ``plot_name`` of a
:ref:`plot<sec_plot_item>` opened by a ``plot`` item.

* ``tm.add_plot_values(name, values)`` adds one point per line of the
  plot. ``values`` is a dictionary of numbers. Its keys are the line
  names.
* ``tm.last_plot_value(name)`` returns the last values of the plot, as a
  dictionary of numbers. Its keys are the line names.

.. code-block:: python

    tm.add_plot_values("bench", {"temperature": 21.4, "pressure": 1013})
    last = tm.last_plot_value("bench")

The plots are opened and closed by the ``plot`` item only.

Other functions
------------------------

Python only.

* ``tm.OS()`` returns the name of the platform: ``"Linux"`` or
  ``"Windows"``.
* ``tm.text_mode()`` returns ``True`` in batch mode (``-b``), ``False``
  in the GUI.
* ``tm.get_main_dir()`` returns the directory of the *testium* program.
  The directory of the test is ``tm.gd("test_directory")``.
* ``tm.timestamp()`` returns the time elapsed since the start of the
  test, as an integer number of tenths of a millisecond. It always
  increases, even if the time of the computer is changed.
* ``tm.timestamp_as_sec()`` returns the same time in seconds.
  ``tm.timestamp_as_sec(value)`` converts a ``tm.timestamp()`` value to
  seconds.
* ``tm.init_timestamp()`` sets the origin of the timestamp to the present
  time.

Debug mode
------------------------

The ``test_debug`` global variable controls debug-only output. Read or write
it via ``tm.gd("test_debug")`` / ``tm.setgd("test_debug", True)``. See
:ref:`Debugging your tests<sec_debugging>`.
