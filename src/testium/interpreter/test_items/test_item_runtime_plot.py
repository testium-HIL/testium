import sys
import importlib
import traceback
from functools import wraps

import api.testium as tm
from runtime.tum_except import ETUMSyntaxError, item_load_context
from interpreter.test_items.test_item import TestItem, test_run
from interpreter.test_items.test_result import TestResult, TestValue
from interpreter.test_items.item_actions import TestItemActions
from interpreter.test_items.item_actions.action import TestItemAction
from interpreter.utils.constants import TestItemType as cst
from interpreter.utils.eval import unwrap_expression
from interpreter.utils.duration import parse_duration
from interpreter.utils.param_decl import Param, ParamSet, LIST
from interpreter.utils import dataset


def _plot_x(ds, x):
    """Abscissas sent to a plot: epoch seconds for a time series."""
    if not ds.time_axis:
        return list(x)
    t0 = ds.date0.timestamp()
    return [t0 + v for v in x]


def _on_data(event, ds, x, rows):
    """Data set listener: forward the change to the plots linked to it."""
    for plot in tm.gd("plot_instances", []) or []:
        if ds.name not in getattr(plot, "datasets", ()):
            continue
        if event == "reset":
            plot.data_reset(ds.name)
        else:
            plot.data_append(ds.name, ds.time_axis, _plot_x(ds, x), rows)


dataset.add_listener(_on_data)


class TestItemPlotAction(TestItemAction):

    def get_plot(self):
        gname = self._prms.expanse(self.token)
        return gname, tm.plot(gname)


class TestItemPlotActionOpen(TestItemPlotAction):

    PARAMS = ParamSet(
        Param("log_path", default=None,
              doc="Optional file to which the plot data are appended."),
        Param("data", default=None,
              doc="Name, or list of names, of the data sets drawn by the "
                  "plot. The plot is updated each time rows are added."),
    )

    def __init__(
        self, action_name, dict_item, parent=None, status_queue=None, filename=""
    ):
        super().__init__(
            action_name,
            cst.TYPE_GRAPH_ACTION,
            dict_item,
            parent,
            status_queue,
            filename=filename,
        )

        self._log_path = self._prms.getParam("log_path", None, required=False)
        self._data = self._prms.getParam("data", None, required=False)

    @test_run
    def execute(self):
        try:
            gname = self._prms.expanse(self.token)
            lpath = self._prms.expanse(self._log_path)
            from interpreter.test_items.test_item_dialog_base import require_qt
            require_qt()
            runtime_plot = importlib.import_module("api.runtime_plot")
            names = self._prms.expanse(self._data)
            if names is None:
                names = []
            elif not isinstance(names, (list, tuple)):
                names = [names]
            names = [str(n) for n in names]
            gr = runtime_plot.RuntimePlot(gname, lpath, names)
            tm.add_plot(gr)
            # Rows already in the data sets.
            for name in names:
                ds = dataset.find(name)
                if ds is not None and ds.x:
                    content = ds.as_dict()
                    x = content.pop(dataset.X)
                    gr.data_append(name, ds.time_axis, _plot_x(ds, x), content)

        except Exception as e:
            self.result.set(
                result=TestValue.FAILURE,
                message="Impossible to open the plot ({}) (exception: {})".format(
                    self._plot_name, e
                ),
            )
            traceback.print_exception(*sys.exc_info())
        else:
            self.result.set(result=TestValue.SUCCESS)


class TestItemPlotActionClose(TestItemPlotAction):

    PARAMS = ParamSet(
        Param("wait_dialog_exit", default=False,
              doc="If true, the close action blocks until the user closes the "
                  "plot window (or timeout)."),
        Param("timeout", default=-1,
              doc="Seconds to wait when wait_dialog_exit is true. Negative ⇒ infinite."),
    )

    def __init__(
        self, action_name, dict_item, parent=None, status_queue=None, filename=""
    ):
        super().__init__(
            action_name,
            cst.TYPE_GRAPH_ACTION,
            dict_item,
            parent,
            status_queue,
            filename=filename,
        )

        self._wait_dialog_exit = self._prms.getParam("wait_dialog_exit", False)
        self._timeout = self._prms.getParam("timeout", -1)

    @test_run
    def execute(self):
        gname, gr = self.get_plot()
        wait_exit = self._prms.expanse(self._wait_dialog_exit)
        tmout = self._prms.expanse(self._timeout)
        try:
            if wait_exit:
                gr.close_wait_dialog_exit(tmout)
            else:
                gr.close()
        except Exception as e:
            self.result.set(
                result=TestValue.FAILURE,
                message="Impossible to close the plot ({}) (exception: {})".format(
                    gname, e
                ),
            )
            traceback.print_exception(*sys.exc_info())
        else:
            self.result.set(result=TestValue.SUCCESS)
        tm.remove_plot(gname)


class TestItemPlotActionPeriodic(TestItemPlotAction):

    PARAMS = ParamSet(
        Param("period", required=True,
              doc="Seconds between two calls of the periodic function, or a duration like '1m 30s'."),
        Param("file", required=True,
              doc="Path to the .py file holding the periodic function."),
        Param("func_name", required=True,
              doc="Name of the periodic function."),
        Param("param", kind=LIST,
              doc="Arguments passed to the periodic function on each call."),
        Param("eval", default="",
              doc="<| |> expression containing $(result), applied to the function's return value."),
    )

    def __init__(
        self, action_name, dict_item, parent=None, status_queue=None, filename=""
    ):
        super().__init__(
            action_name,
            cst.TYPE_GRAPH_ACTION,
            dict_item,
            parent,
            status_queue,
            filename=filename,
        )

        # Periodic function call
        with item_load_context(self.cmd(), self.name(), self.seqFilename()):
            self.period = self._prms.getParam("period", required=True)
            self.file_name = self._prms.getParam("file", required=True)
            self.func_name = self._prms.getParam("func_name", required=True)
            self.params = self._prms.getParamAll("param")
            self.post_eval = self._prms.getParam("eval", default="")

    @test_run
    def execute(self):
        gname, gr = self.get_plot()
        try:
            file = self._prms.expanse(self.file_name)
            func_name = self._prms.expanse(self.func_name)
            param_list = self._prms.getParamFromList(self.params)
            pl = self._prms.expanse(param_list)
            post_eval = self.post_eval
            if post_eval:
                # Same contract as process_result: one <| |> expression.
                post_eval = self._prms.expanse(
                    unwrap_expression(post_eval, "plot 'eval'"))
            period = parse_duration(self._prms.expanse(self.period),
                                    f"plot periodic '{self.name()}' period")
            gr.add_periodic(period, file, func_name, pl, post_eval)

        except:
            traceback.print_exception(*sys.exc_info())
            self.result.set(
                result=TestValue.FAILURE,
                message='Unrecoverable "plot" item error: {}'.format(sys.exc_info()[1])
            )
        else:
            self.result.set(result=TestValue.SUCCESS)


class TestItemPlotActionAdd(TestItemPlotAction):
    def __init__(self, action_name, dict_item, parent=None, status_queue=None, filename=""):
        super().__init__(
            action_name, cst.TYPE_GRAPH_ACTION, dict_item, parent, status_queue, filename=filename
        )

    @test_run
    def execute(self):
        gname, gr = self.get_plot()
        input = self._prms.getData()
        data = {}
        if isinstance(input, str):
            input = self._prms.expanse(input)

        if isinstance(input, dict):
            for k, v in input.items():
                # Literal value; a <| |> expression is resolved by expanse.
                v = self._prms.expanse(v)
                data.update({k: v})

            gr.add(data)

        else:
            self.result.set(
                TestValue.FAILURE,
                f"Plot item ({self._name}) 'add' content must be a dict, "
                f"but got {type(input).__name__} ({input!r}).",
            )
            return

        self.result.set(result=TestValue.SUCCESS)


class TestItemPlotActionLastValues(TestItemPlotAction):

    PARAMS = ParamSet(
        Param("name", kind=LIST,
              doc="List of plot variable names whose last sample is returned. "
                  "Result is stored in $(plv_<plot_name>) as a dict."),
    )

    def __init__(self, action_name, dict_item, parent=None, status_queue=None, filename=""):
        super().__init__(
            action_name, cst.TYPE_GRAPH_ACTION, dict_item, parent, status_queue, filename=filename
        )

    @test_run
    def execute(self):
        gname, gr = self.get_plot()
        test_res = {}
        keys = self._prms.getParam("name", [], processed=True)
        if isinstance(keys, list):
            last_values = gr.last_values()
            for k in keys:
                test_res.update({k: last_values.get(k, None)})
        else:
            self.result.set(
                TestValue.FAILURE,
                f"Plot item ({self._name}) 'name' parameter of 'last_value' action "
                f"must be a list, but got {type(keys).__name__} ({keys!r}).",
            )
            return

        tm.setgd("plv_" + gname, test_res)
        self.result.value = test_res
        self.result.set(result=TestValue.SUCCESS)


class TestItemPlotActionExport(TestItemPlotAction):
    def __init__(self, action_name, dict_item, parent=None, status_queue=None, filename=""):
        super().__init__(
            action_name, cst.TYPE_GRAPH_ACTION, dict_item, parent, status_queue, filename=filename
        )

        self.file_name = self._prms.getData()
        if not isinstance(self.file_name, str):
            raise ETUMSyntaxError(
                f"The '{self.cmd()}' test item named '{self.name()}' 'export' parameter must be a file name",
                self.seqFilename()
            )

    @test_run
    def execute(self):
        gname, gr = self.get_plot()
        fn = self._prms.expanse(self.file_name)
        if gr is not None:
            gr.save(fn)
            print(f"Saved '{gname}' plot in '{fn}'")
        self.result.set(result=TestValue.SUCCESS)


class TestItemPlot(TestItemActions):

    PARAMS = ParamSet(
        Param("plot_name", required=True,
              doc="Identifier of the plot window — referenced by every nested "
                  "action and by $(plv_<plot_name>) for last-values output."),
    )

    ACTIONS = {
        "open": TestItemPlotActionOpen,
        "close": TestItemPlotActionClose,
        "periodic": TestItemPlotActionPeriodic,
        "add": TestItemPlotActionAdd,
        "last_value": TestItemPlotActionLastValues,
        "export": TestItemPlotActionExport,
    }

    def __init__(self, dict_item, parent=None, status_queue=None, filename=""):
        super().__init__(
            cst.TYPE_GRAPH, dict_item, parent, status_queue, filename=filename
        )

        self.actions_token = self._prms.getParam("plot_name", required=True)
