.. _sec_scpi_test_item:

**scpi** test item
============================================================

The ``scpi`` test item sends SCPI commands to a measurement instrument and
checks its answers. The instrument is reached through its VISA address.

.. code-block:: yaml
    :caption: ``scpi`` test item usage example

    - scpi:
        name: Measure the output voltage
        instrument: dmm
        timeout: 2
        steps:
            - open: "TCPIP::192.168.1.20::INSTR"
            - identify:
            - reset: {timeout: 10}
            - write: "CONF:VOLT:DC 10"
            - query:
                cmd: "READ?"
                process_result: "<| 4.9 < $(result) < 5.1 |>"
            - errors:
            - close:

The commands of the examples depend on the instrument. Refer to its
programming manual.

Attributes
-----------------------

Besides the common test item attributes, the ``scpi`` test item has specific
attributes:

* ``instrument``: required. Name of the instrument connection. Every ``scpi``
  item using the same name shares the same connection.
* ``timeout``: time to wait for an answer, in seconds. Default: 2. An action
  can set its own ``timeout``.
* ``mute``: if ``True``, the exchanged commands are not logged. Default:
  ``False``.
* ``steps``: the sequence of actions described below.

All the actions support the ``name`` attribute and the common test item
attributes.

``open`` action
-------------------------

The ``open`` action connects to the instrument.

.. code-block:: yaml
    :caption: open: short and detailed forms

    - open: "USB0::0x1AB1::0x04B0::DS2A1234::INSTR"

    - open:
        resource: "ASRL/dev/ttyUSB0::INSTR"
        baudrate: 115200
        newline: crlf

Parameters:

* ``resource``: VISA address of the instrument. The short form
  ``- open: <address>`` is equivalent to ``- open: {resource: <address>}``.
* ``baudrate``: baud rate of a serial address.
* ``newline``: line ending appended to the commands: ``lf`` (default),
  ``crlf`` or ``cr``.

The address selects the transport:

.. table:: VISA addresses
    :widths: 60, 40

    +-------------------------------------------+----------------------------+
    | **Address**                               | **Transport**              |
    +-------------------------------------------+----------------------------+
    | ``TCPIP::<host>::INSTR``                  | LAN (VXI-11)               |
    +-------------------------------------------+----------------------------+
    | ``TCPIP::<host>::<port>::SOCKET``         | LAN (TCP socket)           |
    +-------------------------------------------+----------------------------+
    | ``USB0::<vendor>::<product>::<sn>::INSTR``| USB (USB-TMC)              |
    +-------------------------------------------+----------------------------+
    | ``ASRL<port>::INSTR``                     | Serial port                |
    +-------------------------------------------+----------------------------+
    | ``GPIB::<address>::INSTR``                | GPIB                       |
    +-------------------------------------------+----------------------------+

Notes:

* The USB transport needs the ``libusb`` library on the computer, and the
  right to access the device. On Linux, a udev rule gives this right to
  the logged-in user. Example for the USB vendor identifier ``1ab1``, in
  ``/etc/udev/rules.d/70-instruments.rules``::

      SUBSYSTEM=="usb", ATTR{idVendor}=="1ab1", TAG+="uaccess"

* The instrument must be set to its USB test and measurement mode
  (USB-TMC). Some instruments offer other USB modes, such as a printer
  mode.
* The GPIB transport needs a GPIB driver on the computer.
* If a vendor VISA library is installed on the computer, it is used.
  Otherwise the built-in implementation is used.
* Opening an instrument name that is already open fails.

``close`` action
---------------------------

The ``close`` action closes the connection. No parameter is required.

An instrument still open at the end of the test run is closed automatically.

``write`` action
---------------------------

The ``write`` action sends a command that has no answer.

.. code-block:: yaml

    - write: "OUTP ON"

``query`` action
---------------------------

The ``query`` action sends a command and reads its answer.

.. code-block:: yaml
    :caption: query: short and detailed forms

    - query: "MEAS:VOLT:DC?"

    - query:
        cmd: "MEAS:VOLT:DC?"
        timeout: 5
        store_result: voltage

    - query: {cmd: ":TRIG:STAT?", until: STOP, timeout: 10}

Parameters:

* ``cmd``: the command to send. The short form ``- query: <command>`` is
  equivalent to ``- query: {cmd: <command>}``.
* ``timeout``: time to wait, in seconds. Default: the item ``timeout``.
* ``until``: if set, the query is repeated until the answer equals this
  value. The action fails if the value is not read before the ``timeout``.
* ``period``: time between two queries when ``until`` is set, in seconds.
  Default: 0.2.
* ``type``: if set, the answer is read as a binary block. See
  :ref:`binary blocks<sec_scpi_block>`.
* ``scale`` and ``offset``: applied to the values of a binary block.

The answer is the result of the action. It is converted as follows:

* an integer if the answer is a signed integer;
* a floating point number if the answer is a number;
* a list if the answer holds several values separated by commas;
* the text of the answer otherwise.

Use ``expected_result`` to compare the result with a value, ``process_result``
to evaluate an expression on it, and ``store_result`` to keep it in a global
variable.

.. code-block:: yaml

    - query: {cmd: "OUTP?", expected_result: 1}
    - query: {cmd: "MEAS:VOLT:DC?", process_result: "<| 4.9 < $(result) < 5.1 |>"}

.. _sec_scpi_block:

Binary blocks
^^^^^^^^^^^^^^^^^^^^^^^^^^^

Instruments send waveforms as binary blocks (IEEE 488.2). With ``type``,
the ``query`` action reads such a block. Its result is the list of the
values.

.. code-block:: yaml
    :caption: reading an oscilloscope trace into a data set

    - query:
        cmd: ":WAV:DATA?"
        type: uint8
        offset: -177
        scale: 0.04
        store_data: trace.ch1

* ``type``: type of the samples: ``uint8``, ``int8``, ``uint16``,
  ``int16`` or ``float32``. The bytes are little-endian. Add the ``_be``
  suffix for big-endian samples, for example ``int16_be``.
* ``scale`` and ``offset``: each value is ``(sample + offset) * scale``.
  Defaults: 1 and 0.
* ``type`` cannot be used with ``until``.
* In the test log, a long list is shortened.

See the :ref:`data<sec_data_test_item>` test item to record, check and
plot the values.

``reset`` action
---------------------------

The ``reset`` action sends ``*RST`` and ``*CLS``, then waits for the end of
the reset with ``*OPC?``.

* ``timeout``: time to wait, in seconds. Default: the item ``timeout``.

``identify`` action
---------------------------

The ``identify`` action sends ``*IDN?``. Its result is a dictionary with the
keys ``manufacturer``, ``model``, ``serial`` and ``firmware``.

.. code-block:: yaml

    - identify:
        process_result: "<| $(result)['model'] == 'MSO2202A' |>"

* ``timeout``: time to wait, in seconds. Default: the item ``timeout``.

``errors`` action
---------------------------

The ``errors`` action reads the error queue of the instrument with
``SYST:ERR?`` until it is empty. The action fails if the queue holds an
error. Its result is the list of the errors read.

* ``timeout``: time to wait for each answer, in seconds. Default: the item
  ``timeout``.
