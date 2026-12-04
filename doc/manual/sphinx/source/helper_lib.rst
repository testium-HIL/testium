.. _sec_python_helper_library:

Python helper library
======================

A Python library of helper functions for Python modules called from
testium ``py_func`` items.

User scripts run inside the ``py_func`` subprocess and interact with testium
through a JSON-RPC bridge, the ``py_func.tm`` module. They must not
import ``api.testium`` or ``interpreter.*`` directly: those are main-process
modules and may not even be reachable in a packaged build (PyInstaller, .deb).

To include the support of this library in a python script, the following
line must be included in the script header:

.. code-block:: python
   :caption: testium helper library import

    import py_func.tm as tm

.. _sec_global_variables_helpers:

Global variables helper functions
----------------------------------
To manage values in the global variables dataset:

.. automodule:: py_func.tm
   :members: gd, setgd, delgd
   :undoc-members:
   :no-index:

Plot helper functions
------------------------

Add values to a running plot or read the last value from it:

.. automodule:: py_func.tm
   :members: add_plot_values, last_plot_value
   :undoc-members:
   :no-index:

Data set helper function
------------------------

Add values to an open :ref:`data set<sec_data_test_item>`:

.. code-block:: python

    tm.add_data("supply", {"vout": 5.02, "iout": 0.31})
    tm.add_data("trace", {"ch1": samples})

* ``tm.add_data(name, values)`` follows the rules of the ``add`` action
  of the ``data`` item.
* A data set is read with ``tm.gd("supply")`` or ``tm.gd("supply.vout")``.
* The function is also available in Lua (``tm.add_data``) and in Tcl
  (``tm::add_data``, with a ``tm::dict`` of columns).

Console helper functions
------------------------

Write to and read from a console opened by a
:ref:`console<sec_console_test_item>` item, by its ``console_name``:

.. code-block:: python

    tm.console_writeln("dut", "version")
    found, text = tm.console_read_until("dut", "OK", 5)
    text = tm.console_read("dut")

* ``tm.console_write(name, text, mute)`` writes the text.
  ``tm.console_writeln`` appends the line ending of the console.
* ``tm.console_read_until(name, expected, timeout, mute, regex)`` reads
  until the expected text is received. It returns ``[found, text]``:
  ``found`` is ``False`` when the timeout expired, ``text`` is the text
  read. ``expected`` and ``regex`` are those of the ``read_until`` action.
* ``tm.console_read(name, mute)`` returns the text received since the
  last read, without waiting. The text can end in the middle of a line.
* ``mute`` and ``regex`` are optional and ``False`` by default. With
  ``mute``, the text is not written to the test log.
* The console must be open. Otherwise the call raises an error.
* A stop request does not interrupt ``tm.console_read_until``: it ends
  at its timeout.
* Do not read the same console from a script and from an item at the
  same time, in a ``parallel`` item.
* The functions are also available in Lua (``tm.console_read``) and in
  Tcl (``tm::console_read name ?mute?``).

.. code-block:: python
    :caption: a stream of lines read from a script and added to a data set

    def read_samples(console, data_set):
        for line in tm.console_read(console, True).splitlines():
            tm.add_data(data_set, {"level": float(line)})

Console and plot **lifecycle** management (``add_console``, ``remove_console``,
``console``, ``add_plot``, ``remove_plot``, ``plot``) is performed by the
``console`` and ``plot`` test items themselves, not from user ``py_func``
scripts. Use those test items to open/close consoles and plots.

Other helper functions
------------------------

.. automodule:: py_func.tm
   :members: OS, get_main_dir, init_timestamp, timestamp, timestamp_as_sec, text_mode
   :undoc-members:
   :no-index:

Debug mode
------------------------

The ``test_debug`` global variable controls debug-only output. Read or write
it via ``tm.gd("test_debug")`` / ``tm.setgd("test_debug", True)``. See
:ref:`Debugging your tests<sec_debugging>`.
