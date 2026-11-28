# SPDX-License-Identifier: EUPL-1.2
# Copyright (c) 2026 François Dausseur

import re
import sys
import time
import traceback

import api.testium as tm
from api.console import STOP_POLL_INTERVAL
from runtime.tum_except import ETUMRuntimeError
from interpreter.test_items.test_item import test_run
from interpreter.test_items.item_actions import TestItemActions
from interpreter.test_items.item_actions.action import TestItemAction
from interpreter.test_items.test_result import TestValue
from interpreter.utils.constants import TestItemType as cst
from interpreter.utils.eval import to_bool_strict
from interpreter.utils.param_decl import Param, ParamSet

_INSTANCES = "scpi"
_NEWLINES = {"lf": "\n", "crlf": "\r\n", "cr": "\r"}
_INT_RE = re.compile(r"[+-]?\d+")
_FLOAT_RE = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?")
# 'type' of a binary block query -> struct format of one sample.
_BLOCK_TYPES = {"uint8": "B", "int8": "b", "uint16": "H", "int16": "h",
                "float32": "f"}
# Values shown in the log for a long list.
_LOG_VALUES = 8
# USB read size: with its 12-byte header a transfer fits in one 512-byte
# packet. Some instruments (Rigol MSO2000A) time out on larger transfers.
_USB_CHUNK = 500
# Upper bound on the SYST:ERR? reads of one 'errors' action.
_MAX_ERRORS = 100

_rm = None


def _resource_manager():
    global _rm
    if _rm is None:
        try:
            import pyvisa
        except ImportError as e:
            raise ETUMRuntimeError(f"pyvisa is not available ({e}).")
        try:
            _rm = pyvisa.ResourceManager()
        except Exception as e:
            raise ETUMRuntimeError(f"No VISA backend could be loaded ({e}).")
    return _rm


def _split_fields(text):
    """Split on the commas that are outside double quotes."""
    fields, current, quoted = [], [], False
    for ch in text:
        if ch == '"':
            quoted = not quoted
        if ch == "," and not quoted:
            fields.append("".join(current))
            current = []
        else:
            current.append(ch)
    fields.append("".join(current))
    return [f.strip() for f in fields]


def _scalar(text):
    if _INT_RE.fullmatch(text):
        return int(text)
    if _FLOAT_RE.fullmatch(text):
        return float(text)
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        return text[1:-1]
    return text


def convert(text):
    """Typed value of an SCPI answer: int, float, str, or a list of them."""
    fields = _split_fields(text.strip())
    if len(fields) == 1:
        return _scalar(fields[0])
    return [_scalar(f) for f in fields]


class ScpiInstrument:
    """One open VISA resource, shared between scpi items by its name."""

    def __init__(self, name, resource, baudrate=None, newline="lf",
                 mute=False):
        self.name = name
        self.resource = resource
        self.mute = mute
        self._baudrate = baudrate
        self._newline = newline
        self._inst = None

    def open(self):
        rm = _resource_manager()
        try:
            inst = rm.open_resource(self.resource)
            inst.read_termination = "\n"
            inst.write_termination = _NEWLINES[self._newline]
            if self._baudrate is not None:
                inst.baud_rate = self._baudrate
            if self.resource.upper().startswith("USB"):
                inst.chunk_size = _USB_CHUNK
        except ETUMRuntimeError:
            raise
        except Exception as e:
            raise ETUMRuntimeError(
                f"Cannot open the VISA resource '{self.resource}' "
                f"({type(e).__name__}: {e}).")
        self._inst = inst

    def close(self):
        if self._inst is not None:
            try:
                self._inst.close()
            except Exception:
                pass
            self._inst = None

    def _log(self, direction, text):
        if not self.mute:
            print(f"  | {direction} {text}")

    def write(self, cmd):
        self._log(">", cmd)
        try:
            self._inst.write(cmd)
        except Exception as e:
            raise ETUMRuntimeError(
                f"Instrument '{self.name}': write of '{cmd}' failed "
                f"({type(e).__name__}: {e}).")

    def query(self, cmd, timeout):
        """Send cmd and return the raw answer line, without its ending."""
        self._log(">", cmd)
        try:
            self._inst.timeout = max(float(timeout), 0.0) * 1000
            answer = self._inst.query(cmd)
        except Exception as e:
            if _is_timeout(e):
                raise ETUMRuntimeError(
                    f"Instrument '{self.name}': no answer to '{cmd}' within "
                    f"the {timeout:g}s timeout.")
            raise ETUMRuntimeError(
                f"Instrument '{self.name}': query '{cmd}' failed "
                f"({type(e).__name__}: {e}).")
        answer = answer.strip("\r\n")
        self._log("<", answer)
        return answer


    def query_block(self, cmd, timeout, block_type):
        """Send cmd and return the samples of the binary block answer."""
        name, _, order = str(block_type).partition("_")
        if name not in _BLOCK_TYPES or order not in ("", "be"):
            raise ETUMRuntimeError(
                f"Unknown 'type' {block_type!r}. Accepted: "
                f"{', '.join(_BLOCK_TYPES)}, with an optional '_be' suffix.")
        self._log(">", cmd)
        try:
            self._inst.timeout = max(float(timeout), 0.0) * 1000
            values = self._inst.query_binary_values(
                cmd, datatype=_BLOCK_TYPES[name],
                is_big_endian=(order == "be"), container=list)
        except Exception as e:
            if _is_timeout(e):
                raise ETUMRuntimeError(
                    f"Instrument '{self.name}': no answer to '{cmd}' within "
                    f"the {timeout:g}s timeout.")
            raise ETUMRuntimeError(
                f"Instrument '{self.name}': binary query '{cmd}' failed "
                f"({type(e).__name__}: {e}).")
        self._log("<", f"{len(values)} {name} values")
        return values


def _short(values):
    if len(values) <= _LOG_VALUES:
        return str(values)
    head = ", ".join(str(v) for v in values[:_LOG_VALUES])
    return f"[{head}, ...] ({len(values)} values)"


def _is_timeout(exc):
    try:
        from pyvisa.errors import VisaIOError
        from pyvisa.constants import StatusCode
    except ImportError:
        return False
    return (isinstance(exc, VisaIOError)
            and exc.error_code == StatusCode.error_timeout)


def _instances():
    return tm.gd(_INSTANCES + "_instances", [])


def _find(name):
    for inst in _instances():
        if inst.name == name:
            return inst
    return None


class TestItemScpiAction(TestItemAction):

    # Scalar body accepted: '- query: "*IDN?"' is '- query: {cmd: "*IDN?"}'.
    BODY_PARAM = None

    def __init__(
        self, action_name, dict_item, parent=None, status_queue=None, filename=""
    ):
        body = type(self).BODY_PARAM
        if body is not None and not isinstance(dict_item, dict):
            dict_item = {body: dict_item}
        super().__init__(
            action_name,
            cst.TYPE_SCPI_ACTION,
            dict_item,
            parent,
            status_queue,
            filename=filename,
        )

    def instrument_name(self):
        name = self._prms.expanse(self.token["instrument"])
        if not isinstance(name, str) or name.strip() == "":
            raise ETUMRuntimeError(
                "'instrument' is missing, empty or unresolved (resolved to "
                f"{name!r}) on the 'scpi' item '{self.parent()._name}'.",
                self.seqFilename(),
            )
        return name

    def instrument(self):
        name = self.instrument_name()
        inst = _find(name)
        if inst is None:
            raise ETUMRuntimeError(
                f"Instrument '{name}' is not open: an 'open' action for "
                f"instrument '{name}' must succeed before this action.",
                self.seqFilename(),
            )
        inst.mute = to_bool_strict(
            self._prms.expanse(self.token["mute"]), "'mute'")
        return inst

    def timeout(self):
        value = self._prms.getParam("timeout", default=None, processed=True)
        if value is None:
            value = self._prms.expanse(self.token["timeout"])
        try:
            return float(value)
        except (TypeError, ValueError):
            raise ETUMRuntimeError(
                f"'timeout' must be a number of seconds (got {value!r}).")

    def number(self, key, default):
        value = self._prms.getParam(key, default=default, processed=True)
        try:
            return float(value)
        except (TypeError, ValueError):
            raise ETUMRuntimeError(
                f"'{key}' must be a number (got {value!r}).")

    def command(self):
        cmd = self._prms.getParam("cmd", default=None, processed=True)
        if cmd is None or str(cmd).strip() == "":
            raise ETUMRuntimeError(
                f"The '{self._name}' action has no command to send.")
        return str(cmd)

    def run(self):
        """Action body. Returns the result value, or None."""
        raise NotImplementedError

    @test_run
    def execute(self):
        try:
            value = self.run()
        except ETUMRuntimeError as e:
            # Expected failure (not open, timeout, bad parameter): plain message.
            self.result.set(result=TestValue.FAILURE, message=e._message)
        except Exception as e:
            traceback.print_exception(*sys.exc_info())
            self.result.set(
                result=TestValue.FAILURE,
                message=f"Error in the scpi '{self._name}' action ({e})",
            )
        else:
            if value is not None:
                self.result.value = value
            self.result.set(result=TestValue.SUCCESS)


class TestItemScpiOpen(TestItemScpiAction):

    PARAMS = ParamSet(
        Param("resource", required=True,
              doc="VISA address of the instrument, e.g. "
                  "'TCPIP::192.168.1.20::INSTR', "
                  "'USB0::0x1AB1::0x04B0::DS2A1234::INSTR' or "
                  "'ASRL/dev/ttyUSB0::INSTR'."),
        Param("baudrate", default=None,
              doc="Baud rate of a serial (ASRL) resource."),
        Param("newline", default="lf",
              doc="Line ending appended to the commands: 'lf' (default), "
                  "'crlf' or 'cr'."),
    )
    BODY_PARAM = "resource"

    def run(self):
        name = self.instrument_name()
        if _find(name) is not None:
            raise ETUMRuntimeError(
                f"Instrument '{name}' is already open.")
        resource = self._prms.getParam("resource", default=None, processed=True)
        if not isinstance(resource, str) or resource.strip() == "":
            raise ETUMRuntimeError(
                "'resource' must be a VISA address (resolved to "
                f"{resource!r}).")
        baudrate = self._prms.getParam("baudrate", default=None, processed=True)
        if baudrate is not None:
            try:
                baudrate = int(baudrate)
            except (TypeError, ValueError):
                raise ETUMRuntimeError(
                    f"'baudrate' must be a number (got {baudrate!r}).")
        newline = self._prms.getParam("newline", default="lf", processed=True)
        if newline not in _NEWLINES:
            raise ETUMRuntimeError(
                f"'newline' must be 'lf', 'crlf' or 'cr' (got {newline!r}).")
        inst = ScpiInstrument(name, resource, baudrate, newline)
        inst.open()
        instances = _instances()
        instances.append(inst)
        tm.setgd(_INSTANCES + "_instances", instances)
        print(f"  | instrument '{name}' opened on {resource}")


class TestItemScpiClose(TestItemScpiAction):

    PARAMS = ParamSet()

    def run(self):
        # Closing an instrument that is not open is not an error.
        inst = _find(self.instrument_name())
        if inst is not None:
            inst.close()
            instances = _instances()
            instances.remove(inst)
            tm.setgd(_INSTANCES + "_instances", instances)


class TestItemScpiWrite(TestItemScpiAction):

    PARAMS = ParamSet(
        Param("cmd", required=True, doc="SCPI command to send."),
    )
    BODY_PARAM = "cmd"

    def run(self):
        self.instrument().write(self.command())


class TestItemScpiQuery(TestItemScpiAction):

    PARAMS = ParamSet(
        Param("cmd", required=True, doc="SCPI query to send."),
        Param("timeout", default=None,
              doc="Seconds to wait for the answer, or for the 'until' value. "
                  "Default: the item timeout."),
        Param("until", default=None,
              doc="If set, the query is repeated until the answer equals "
                  "this value."),
        Param("period", default=0.2,
              doc="Seconds between two queries when 'until' is set."),
        Param("type", default=None,
              doc="If set, the answer is read as a binary block of samples "
                  "of this type: uint8, int8, uint16, int16 or float32, with "
                  "an optional '_be' suffix for big-endian. The result is "
                  "the list of values."),
        Param("scale", default=1,
              doc="With 'type': value = (sample + offset) * scale."),
        Param("offset", default=0,
              doc="With 'type': value = (sample + offset) * scale."),
    )
    BODY_PARAM = "cmd"

    def run(self):
        inst = self.instrument()
        cmd = self.command()
        timeout = self.timeout()
        raw_until = self._prms.getParam("until", default=None)
        block_type = self._prms.getParam("type", default=None, processed=True)
        if block_type is not None:
            if raw_until is not None:
                raise ETUMRuntimeError(
                    "'type' and 'until' cannot be used together.")
            scale = self.number("scale", 1)
            offset = self.number("offset", 0)
            values = inst.query_block(cmd, timeout, block_type)
            if scale != 1 or offset != 0:
                values = [(v + offset) * scale for v in values]
            if not inst.mute:
                print(f"  | = {_short(values)}")
            return values
        if raw_until is None:
            return convert(inst.query(cmd, timeout))

        until = self._prms.expanse(raw_until)
        try:
            period = float(
                self._prms.getParam("period", default=0.2, processed=True))
        except (TypeError, ValueError):
            raise ETUMRuntimeError("'period' must be a number of seconds.")
        deadline = time.monotonic() + timeout
        while True:
            value = convert(inst.query(cmd, timeout))
            if value == until or str(value) == str(until):
                return value
            if time.monotonic() + period > deadline:
                raise ETUMRuntimeError(
                    f"Instrument '{inst.name}': '{cmd}' did not answer "
                    f"{until!r} within the {timeout:g}s timeout (last "
                    f"answer: {value!r}).")
            self._wait(period)

    def _wait(self, duration):
        end = time.monotonic() + duration
        while True:
            if self.isStopped():
                raise ETUMRuntimeError("scpi query aborted on stop request.")
            remaining = end - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(remaining, STOP_POLL_INTERVAL))


class TestItemScpiReset(TestItemScpiAction):

    PARAMS = ParamSet(
        Param("timeout", default=None,
              doc="Seconds to wait for the end of the reset. Default: the "
                  "item timeout."),
    )

    def run(self):
        inst = self.instrument()
        inst.write("*RST")
        inst.write("*CLS")
        inst.query("*OPC?", self.timeout())


class TestItemScpiIdentify(TestItemScpiAction):

    PARAMS = ParamSet(
        Param("timeout", default=None,
              doc="Seconds to wait for the answer. Default: the item "
                  "timeout."),
    )

    def run(self):
        answer = self.instrument().query("*IDN?", self.timeout())
        fields = [f.strip() for f in answer.split(",")]
        fields += [""] * (4 - len(fields))
        return {
            "manufacturer": fields[0],
            "model": fields[1],
            "serial": fields[2],
            "firmware": ",".join(fields[3:]),
        }


class TestItemScpiErrors(TestItemScpiAction):

    PARAMS = ParamSet(
        Param("timeout", default=None,
              doc="Seconds to wait for each answer. Default: the item "
                  "timeout."),
    )

    def run(self):
        inst = self.instrument()
        timeout = self.timeout()
        errors = []
        for _ in range(_MAX_ERRORS):
            answer = inst.query("SYST:ERR?", timeout)
            code = convert(answer)
            if isinstance(code, list):
                code = code[0]
            if not isinstance(code, int):
                raise ETUMRuntimeError(
                    f"Instrument '{inst.name}': unexpected answer to "
                    f"'SYST:ERR?': {answer!r}.")
            if code == 0:
                break
            errors.append(answer)
        # Set before raising: the list stays available on failure.
        self.result.value = errors
        if errors:
            raise ETUMRuntimeError(
                "Instrument errors: " + "; ".join(errors))
        return errors


class TestItemSCPI(TestItemActions):
    """scpi item: SCPI commands sent to an instrument through VISA."""

    PARAMS = ParamSet(
        Param("instrument", required=True,
              doc="Identifier of the instrument, shared by every scpi item "
                  "using the same connection."),
        Param("timeout", default=2,
              doc="Default seconds to wait for an answer."),
        Param("mute", default=False,
              doc="If true, the exchanged commands are not logged."),
    )

    ACTIONS = {
        "open": TestItemScpiOpen,
        "close": TestItemScpiClose,
        "write": TestItemScpiWrite,
        "query": TestItemScpiQuery,
        "reset": TestItemScpiReset,
        "identify": TestItemScpiIdentify,
        "errors": TestItemScpiErrors,
    }

    def __init__(self, dict_item, parent=None, status_queue=None, filename=""):
        super().__init__(
            cst.TYPE_SCPI, dict_item, parent, status_queue, filename=filename
        )
        self.actions_token = {
            "instrument": self._prms.getParam("instrument", required=True),
            "timeout": self._prms.getParam("timeout", default=2),
            "mute": self._prms.getParam("mute", default=False),
        }
