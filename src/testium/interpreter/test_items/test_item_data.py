# SPDX-License-Identifier: EUPL-1.2
# Copyright (c) 2026 François Dausseur

import sys
import traceback

from runtime.tum_except import ETUMRuntimeError
from interpreter.test_items.test_item import test_run, COMMON_PARAMS
from interpreter.test_items.item_actions import TestItemActions
from interpreter.test_items.item_actions.action import TestItemAction
from interpreter.test_items.test_result import TestValue
from interpreter.utils import dataset
from interpreter.utils.constants import TestItemType as cst
from interpreter.utils.param_decl import Param, ParamSet
from interpreter.utils.paths import abs_path_from_file


class TestItemDataAction(TestItemAction):

    def __init__(
        self, action_name, dict_item, parent=None, status_queue=None, filename=""
    ):
        super().__init__(
            action_name,
            cst.TYPE_DATA_ACTION,
            dict_item,
            parent,
            status_queue,
            filename=filename,
        )

    def data_name(self):
        name = self._prms.expanse(self.token["data_name"])
        if not isinstance(name, str) or name.strip() == "":
            raise ETUMRuntimeError(
                "'data_name' is missing, empty or unresolved (resolved to "
                f"{name!r}) on the 'data' item '{self.parent()._name}'.",
                self.seqFilename(),
            )
        return name

    def number(self, key):
        value = self._prms.getParam(key, default=None, processed=True)
        if value is None:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            raise ETUMRuntimeError(
                f"'{key}' must be a number (got {value!r}).")

    def run(self):
        """Action body. Returns the result value, or None."""
        raise NotImplementedError

    @test_run
    def execute(self):
        try:
            value = self.run()
        except ETUMRuntimeError as e:
            self.result.set(result=TestValue.FAILURE, message=e._message)
        except Exception as e:
            traceback.print_exception(*sys.exc_info())
            self.result.set(
                result=TestValue.FAILURE,
                message=f"Error in the data '{self._name}' action ({e})",
            )
        else:
            if value is not None:
                self.result.value = value
            self.result.set(result=TestValue.SUCCESS)


class TestItemDataOpen(TestItemDataAction):

    PARAMS = ParamSet(
        Param("file", default=None,
              doc="CSV file filled as the rows are added. Without it the "
                  "data set stays in memory."),
        Param("x_start", default=None,
              doc="Abscissa of the first row, for evenly spaced rows."),
        Param("x_step", default=None,
              doc="Abscissa step between two rows, for evenly spaced rows."),
    )

    def run(self):
        file = self._prms.getParam("file", default=None, processed=True)
        if file is not None:
            file = str(abs_path_from_file(str(file)))
        try:
            dataset.open_dataset(
                self.data_name(), file,
                self.number("x_start"), self.number("x_step"))
        except OSError as e:
            raise ETUMRuntimeError(
                f"Cannot create the data file '{file}' ({e}).")


class TestItemDataAdd(TestItemDataAction):
    # Unstructured body: the keys are the column names.

    def run(self):
        body = self._prms.getData()
        if not isinstance(body, dict):
            raise ETUMRuntimeError(
                "The 'add' action expects a mapping of columns "
                f"(got {body!r}).")
        common = set(COMMON_PARAMS.names())
        values = {k: self._prms.expanse(v) for k, v in body.items()
                  if k not in common}
        dataset.add(self.data_name(), values)


class TestItemDataStats(TestItemDataAction):

    PARAMS = ParamSet(
        Param("column", default=None,
              doc="Column to compute on. Default: every column."),
        Param("compute", default=None,
              doc="Statistic name, or list of names, among count, sum, min, "
                  "max, mean, std, first, last. Default: all of them."),
    )

    def run(self):
        column = self._prms.getParam("column", default=None, processed=True)
        compute = self._prms.getParam("compute", default=None, processed=True)
        return dataset.get(self.data_name()).stats(column, compute)


class TestItemData(TestItemActions):
    """data item: a named set of numeric columns sharing one x axis."""

    PARAMS = ParamSet(
        Param("data_name", required=True,
              doc="Identifier of the data set, shared by every data item "
                  "using it."),
    )

    ACTIONS = {
        "open": TestItemDataOpen,
        "add": TestItemDataAdd,
        "stats": TestItemDataStats,
    }

    def __init__(self, dict_item, parent=None, status_queue=None, filename=""):
        super().__init__(
            cst.TYPE_DATA, dict_item, parent, status_queue, filename=filename
        )
        self.actions_token = {
            "data_name": self._prms.getParam("data_name", required=True),
        }
