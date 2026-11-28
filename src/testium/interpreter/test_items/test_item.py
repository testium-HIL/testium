from functools import wraps
from time import sleep
import yaml
from copy import deepcopy
from interpreter.test_items.test_result import TestResult, TestValue
import api.testium as tm
from interpreter.utils.params import TestItemParams
from interpreter.utils.param_decl import (
    Param, ParamSet, LIST, BLOCK, unknown_keys, missing_required,
)
from interpreter.utils.constants import TestItemType as cst_type
from interpreter.utils.eval import (post_evaluate, to_bool_strict,
                                    unwrap_expression)
from interpreter.utils.step_ctrl import JumpRequested
import interpreter.utils.dataset as dataset
from interpreter.utils.shorten import short
from runtime.tum_except import ETUMSyntaxError, ETUMRuntimeError, \
    item_load_context, wrap_lines

LOG_TEST_STOP = '<----- step "{}" finished'
LOG_TEST_START = '-----> step "{}" started'


# Parameters accepted by every test item, regardless of its type. Subclasses
# concatenate their own ``PARAMS`` to this set; the merged result drives
# unknown-param warnings and (later) the LSP schema export.
COMMON_PARAMS = ParamSet(
    Param("name",            doc="Display name shown in the GUI tree and reports."),
    Param("doc",             doc="Free-form documentation; surfaced in tooltips."),
    Param("skipped",         doc="Boolean or <| |> expression; if true the step "
                                 "is skipped. Static: evaluated at load time."),
    Param("key",             doc="Report key used to classify the result "
                                 "(typically <test>_PASS or <test>_FAIL)."),
    Param("stop_on_failure", doc="Boolean or <| |> expression; if true, abort "
                                 "the surrounding container on failure."),
    Param("execute_on_stop", doc="Boolean or <| |> expression; if true, run this "
                                 "step even when its container is being stopped "
                                 "(cleanup)."),
    Param("process_result",  doc="<| |> expression containing $(result), applied "
                                 "to the test result."),
    Param("store_result",    doc="Global-dict key in which to store the test result."),
    Param("store_data",      doc="'<data set>.<column>' to which the test result "
                                 "is added. The data set must be open."),
    Param("expected_result", doc="Expected outcome, compared literally; a <| |> "
                                 "expression is evaluated first."),
    Param("no_fail",         doc="Boolean or <| |> expression; if true, never "
                                 "report a FAILURE for this step."),
    Param("report",          doc="Per-step reporting override."),
    Param("condition",       doc="Boolean or <| |> expression gating each run; "
                                 "false ⇒ the step is skipped."),
    Param("steps",  kind=LIST, doc="Children (for container items)."),
    Param("seq_filename",    doc="(internal) source .tum file of this step; injected "
                                 "by the loader."),
)


class TestItem:
    pass


def test_run(f):
    @wraps(f)
    def wrapper(self):
        # Seek mode (jump): fall through instantly. Fresh result so already-
        # executed items keep their real in-memory result on a backward jump;
        # parents aggregate the NORUN like a disabled item.
        if self.step_ctrl is not None and self.step_ctrl.seek_skip(self):
            return TestResult(self, TestValue.NORUN, "skipped by jump")

        if self.skipped:
            self.result.set(TestValue.NORUN, "test skipped")
            print("Test is skipped.")
            return self.result

        if not self.enabled:
            self.result.set(TestValue.NORUN, "test disabled")
            print("Test is disabled.")
            return self.result

        self.run_test_init()

        # The item could not be loaded (e.g. a missing module): FAIL at run.
        # run_test_end -> write_footer prints the message.
        if self._load_error is not None:
            self.result.set(TestValue.FAILURE, self._load_error)
            self.run_test_end()
            return self.result

        # Register as the item step commands originate from while paused.
        # Done here (not in run_test_init) because _is_paused can also be set
        # externally (cycle re-iterations).
        if self._is_paused and self.step_ctrl is not None:
            self.step_ctrl.notify_paused(self)
            self._sendStatusPaused()
        while self._is_paused:
            sleep(0.2)
            if self.isStopped() :
                self.result.set(TestValue.NORUN, "test stopped")
                print("Test is Stopped.")
                self._is_stopped = False    # Restore state for next run
                self._is_paused = False
                if self.step_ctrl is not None:
                    self.step_ctrl.clear_paused(self)
                if self.is_container:
                    self.report.decLevel()
                return self.result
            if self.step_ctrl is not None and self.step_ctrl.jump_pending():
                self._is_paused = False
                self.step_ctrl.clear_paused(self)
                self._abandon_for_jump()
                raise JumpRequested()
        if self.step_ctrl is not None:
            self.step_ctrl.clear_paused(self)

        # Conditional execution
        raw_condition = self._prms.getParam(
            "condition", default=None, processed=False
        )
        if raw_condition is None:
            condition = True
        else:
            c = self._prms.expanse(raw_condition)
            try:
                condition = to_bool_strict(c, "'condition'")
            except ETUMRuntimeError as e:
                self.result.set(TestValue.FAILURE, str(e))
                self.run_test_end()
                return self.result

            if raw_condition == c:
                msg = f'"{c}"'
            else:
                msg = f'"{raw_condition}" --> "{c}"'

        # Do we have to skip the test because of a true condition ?
        if condition:
            if not raw_condition is None:
                msg = "condition met: " + msg
                self.result.reported = {"input_condition": msg}
                print(msg)
            # Test preparation. A configuration error reported there must
            # FAIL this item with its message, not abort the whole campaign
            # with a traceback.
            try:
                self.run_before_test()
            except ETUMRuntimeError as e:
                self.result.set(TestValue.FAILURE, str(e))
                self.run_test_end()
                return self.result
            # Test execution
            try:
                # Recorded before the body: a step that crashes must still
                # be the jump_back target. _is_step, not is_container:
                # unittest/pytest flip the latter for report indentation.
                if self.step_ctrl is not None and self._is_step \
                        and self.parent() is not None:
                    self.step_ctrl.note_executed(self)
                f(self)
            except JumpRequested:
                self._abandon_for_jump()
                raise
        else:
            msg = "condition not met: " + msg
            self.result.set(TestValue.NORUN, msg)
            self.result.reported = {"input_condition": msg}
        self.run_test_end()

        return self.result


    return wrapper


def test_data(item: TestItem, child: dict) -> dict:
    return {
        item.id(): {
            "id": item.id(),
            "name": item.name(),
            "type": item.type(),
            "doc": None if (item.doc() == "") or (item.doc() == None) else item.doc(),
            "content": item.content(),
            "folded": item.is_folded,
            "seq_filename": item.seqFilename(),
            "child": child,
        }
    }


class TestItem:
    # Subclasses override with their own ParamSet to opt into the declarative
    # validation. While ``PARAMS`` is empty / unset, the base class skips the
    # unknown-param check for this item type — keeps the migration incremental.
    PARAMS = None

    def __init__(
        self, dict_item: dict = None, parent: TestItem = None, status_queue=None, filename = ""
    ):
        self.enabled = True
        self.skipped = False
        self.is_container = True
        # True for items that are a step of their own (jump_back targets);
        # containers of test items (group, cycle, parallel) set it False.
        self._is_step = True
        self.is_folded = False
        self._children = []
        self._parent = parent
        self._id = id(self)
        self._type = cst_type.TYPE_ROOT
        self._report_key = None
        self._reported = None
        self.status_queue = status_queue
        self._execute_on_stop_raw = False
        self._post_eval = None
        self._store_result = None
        self._store_data = None
        self._expected_result = None
        self._no_fail = None
        self._is_stopped = False
        self._load_error = None
        self._is_running = False
        self._is_breakpoint = False
        self._bp_condition = None
        self._is_paused = False
        self._stop_on_failure_raw = False
        self._doc = ""
        self._name = ""
        self.report = None
        # Shared StepController, assigned after load by TestSet (like report).
        self.step_ctrl = None
        self._dict_item = self._filter_dict_item(dict_item)
        self._seq_filename = filename

        if parent is not None:
            parent.addChild(self)

        if dict_item is not None:
            # creation of the params object
            self._prms = TestItemParams(dict_item, parent, owner=self)

            # Declarative-params validation. Only kicks in when the concrete
            # subclass declares ``PARAMS`` — items not yet migrated stay
            # silent. Warnings (not errors) during the migration window so
            # existing .tum files don't break suddenly; will be flipped to
            # errors once every item has migrated.
            self._validate_declared_params(dict_item)

            # getting parameters for the test item
            try:
                self._name = self._prms.getParam("name", default="", processed=True)
                # robustness if "name:" followed by an empty string in the yaml.
                if self._name == None:
                    self._name = ""
                s = self._prms.getParam("skipped", default=None, processed=True)
                if s is not None:
                    try:
                        self.skipped = to_bool_strict(s, "'skipped'")
                    except Exception as e:
                        raise ETUMSyntaxError(
                            f"'{self.cmd()}' test item named '{self.name()}':\n{e}",
                            self.seqFilename(),
                        ) from e
                # This allow disabling test item directly by using its name inside param.yaml file
                elif self._name in tm.gd("skipped_test_item", []):
                    self.skipped = True
                else:
                    self.skipped = False

                self._report_key = self._prms.getParam("key", default=None)
                # Kept raw: expanded at run time by the matching properties.
                self._stop_on_failure_raw = self._prms.getParam(
                    "stop_on_failure", default=False
                )
                self._doc = self._prms.getParam("doc", default="", processed=True)
                #
                self._execute_on_stop_raw = self._prms.getParam(
                    "execute_on_stop", default=False
                )

                if "process_result" in dict_item:
                    self._post_eval = dict_item["process_result"]

                if "store_result" in dict_item:
                    self._store_result = dict_item["store_result"]

                if "store_data" in dict_item:
                    self._store_data = dict_item["store_data"]

                if "expected_result" in dict_item:
                    self._expected_result = dict_item["expected_result"]

                if "no_fail" in dict_item:
                    self._no_fail = dict_item["no_fail"]

                self.banner = LOG_TEST_START.format(self._name)
                self.footer = LOG_TEST_STOP.format(self._name)

            except ETUMSyntaxError:
                raise
            except Exception as e:
                raise ETUMSyntaxError(
                    f"The '{self.cmd()}' test item named '{self.name()}' has an unexpected loading error: {e}",
                    self.seqFilename(),
                ) from e

        self.result = TestResult(self, TestValue.FAILURE, "Failure by default")

    def _validate_declared_params(self, dict_item):
        """Warn on unknown / missing-required params, if PARAMS is declared.

        The check is opt-in per subclass: it only runs when the concrete
        class sets a non-empty ``PARAMS`` attribute. Items not yet migrated
        produce no diagnostics — preserving the historical "silently accept
        anything" behavior until they get their declaration.
        """
        if not self.PARAMS:
            return
        # ``self._type``/``self._name`` are not set yet at this point (the
        # subclass completes them after super().__init__). The loader prefixes
        # errors with the item keyword and path; name the instance here.
        label = f"item '{dict_item.get('name', '')}'"
        declared = COMMON_PARAMS + self.PARAMS
        unknown = unknown_keys(declared, dict_item)
        if unknown:
            accepted = ", ".join(sorted(declared.names()))
            for k in unknown:
                tm.print_warn(
                    f"{label}: unknown parameter '{k}'. Accepted: {accepted}."
                )
        missing = missing_required(declared, dict_item)
        for k in missing:
            raise ETUMSyntaxError(
                f"{label}: required parameter '{k}' is missing.",
                self._seq_filename,
            )

    def _filter_dict_item(self, dict_item):
        # Stores the content of the step to be displayed
        # in the GUI
        c = {}
        if isinstance(dict_item, dict):
            for k, v in dict_item.items():
                if k == "steps" or k == "name" or k == "doc" or k == "seq_filename":
                    continue
                if isinstance(v, (list, dict)):
                    val = deepcopy(v)
                else:
                    val = v
                c.update({k: val})
        else:
            c = str(dict_item)

        return c

    # default behavior... must be overloaded by children
    # this is mostly used by root item
    @test_run
    def execute(self):
        test_results = []
        i = 0
        to_be_stopped = False
        while (not self.isStopped()) and (i < self.childCount()) and not to_be_stopped:
            try:
                test_res = self.child(i).execute()
            except JumpRequested:
                # Root only: convert the unwound jump into an active seek and
                # re-enter from the first child (non-route items fall through).
                if self.parent() is None and self.step_ctrl is not None \
                        and self.step_ctrl.take_jump():
                    i = 0
                    test_results = []
                    continue
                raise
            test_results.append(test_res)
            i = i + 1
            if test_res.test_result == TestValue.FAILURE and self._stop_on_failure:
                to_be_stopped = True
        if self.isStopped() or to_be_stopped:
            for j in range(self.childCount()):
                if self.child(j).executedOnStop() and (j >= i):
                    self.child(j).execute()
            if to_be_stopped:
                self.result.set(TestValue.FAILURE, "test stopped on failure")
            else:
                self.result.test_result = self.__aggregate(test_results)
        else:
            self.result.test_result = self.__aggregate(test_results)
            self.result.message = "Test run failed"

    def __aggregate(self, test_results):
        # Only FAILURE fails the run, like group/cycle aggregation: NORUN
        # (unchecked, condition not met, skipped by jump) is neutral.
        for res in test_results:
            if res.test_result == TestValue.FAILURE:
                return TestValue.FAILURE
        return TestValue.SUCCESS

    def write_banner(self):
        if self.parent() is not None:
            s = self.banner
            s = (s + "{:>" + str(max(1, 80 - len(s))) + "}").format(
                str("@@{}@@".format(self.t0))
            )
            print(s)

    def write_footer(self):
        if self.parent() is not None:
            print(wrap_lines(self.result.message))
            print(self.footer + f": {str(self.result.test_result)}")

    def run_test_init(self):
        """Common test items execution initialization."""
        self.t0 = tm.timestamp()
        if self._name != "":
            tm.setgd("ts_start_" + self._name, self.t0)
        self.duration = -1
        self.write_banner()
        self._is_running = True
        self._sendStatusStarted()
        # Pause arming: breakpoint > jump arrival > armed step > run-level
        # pause request. arrived() is consumed unconditionally: the seek must
        # end at the target even when the target also holds a breakpoint.
        arrival = self.step_ctrl is not None and self.step_ctrl.arrived(self)
        if self._is_breakpoint and self._breakpoint_hit():
            self._is_paused = True
            if self.step_ctrl is not None:
                # Breakpoint hit while a step is pending: the breakpoint wins.
                self.step_ctrl.disarm()
        elif arrival == 'pause':
            self._is_paused = True
        elif arrival == 'run':
            # Re-run arrival: this item runs, the armed step pauses the next.
            pass
        elif self.step_ctrl is not None and self.step_ctrl.should_pause(self):
            self._is_paused = True
        elif self.step_ctrl is not None and self.step_ctrl.pause_requested():
            self._is_paused = True

        if self.is_container:
            self.report.incLevel()

        self._reported = self._prms.getParam("report", default=None, processed=False)

    def run_before_test(self):
        """Peace of code executed just before the test is
        executed.
        """
        pass

    def run_test_end(self):
        """Common test items execution closure."""
        if self.is_container:
            self.report.decLevel()

        # Post evaluation of the test result
        self.process_result()
        # expected_result treatment
        self.result_expected()
        # Store result in a global variable if requested (before no_fail so
        # the real outcome is captured when result.value is None)
        self.store_result()
        self.store_data()
        # Case of the no_fail true parameter
        self.process_no_fail()

        self.result.sendStatus(self.status_queue)
        if not self.result.value is None:
            # The documented contract: the returned value, type preserved.
            tm.setgd("last_step_result", self.result.value)
        else:
            tm.setgd("last_step_result", str(self.result.test_result))
        self.write_footer()
        self._is_running = False
        self._is_stopped = False
        self.t1 = tm.timestamp()
        self.duration = self.t1 - self.t0
        if self._name != "":
            tm.setgd("ts_end_" + self._name, self.t1)
            tm.setgd("ts_duration_" + self._name, tm.timestamp_as_sec(self.duration))
        rk = self._prms.expanse(self._report_key)

        # Report value export
        if hasattr(self.report, "value") and self.report.value is not None:
            self.result.reported = {"result": self.report.value}

        if not self._reported is None:
            self.process_report(self._reported)
        self.report.addTest(self, self.result, rk)
        self._sendStatusFinished()
        

    def process_result(self):
        if self._post_eval is None:
            return
        print(f"Post-processed the test result:")
        r = self.result.value
        pe = self._post_eval
        try:
            # Unwrapped before expansion: $(result) is substituted by
            # post_evaluate, the other $() by expanse.
            inner = unwrap_expression(self._post_eval, "'process_result'")
            pe = self._prms.expanse(inner)
            self.result.value = self.post_evaluate(pe)
            print(f"   was: {short(r)}")
            print(f"   is:  {short(self.result.value)}")
            if isinstance(self.result.value, bool):
                self.result.set(
                    TestValue.SUCCESS if self.result.value
                    else TestValue.FAILURE,
                    f"process_result is {self.result.value}")
        except Exception as e:
            print("   Result processing failed!")
            print(short(e))
            self.result.set(
                TestValue.FAILURE,
                f'Result processing failed: {short(e)} '
                f'(expression: "{short(pe)}")')

    def store_result(self):
        if self._store_result is None:
            return
        var_name = self._prms.expanse(self._store_result)
        if self.result.value is None:
            value = str(self.result.test_result)
        else:
            value = self.result.value
        tm.setgd(var_name, value)
        print(f"Stored result in '$({var_name})': {short(value)}")

    def store_data(self):
        if self._store_data is None:
            return
        target = self._prms.expanse(self._store_data)
        if self.result.value is None:
            if self.result.test_result == TestValue.SUCCESS:
                self.result.set(
                    TestValue.FAILURE,
                    f"store_data: the item has no value to add to '{target}'.")
            return
        try:
            dataset.store(target, self.result.value)
        except ETUMRuntimeError as e:
            self.result.set(TestValue.FAILURE, f"store_data: {e._message}")

    def process_report(self, report_eval):
        tm.print_debug(f"Export reported values:")
        rep_eval = self._prms.expanse(report_eval)
        if isinstance(rep_eval, dict):
            self.result.reported = rep_eval
            if tm.debug_enabled():
                for k, v in rep_eval.items():
                    tm.print_debug(f"   {k}: {short(v)}")
        else:
            tm.print_debug("   Failed: the reported value must be a dictionnary.")

    def result_expected(self):
        if self._expected_result is None:
            return
        res = self.result.value

        # Literal comparison value; a <| |> expression is resolved by
        # expanse. No implicit evaluation.
        eres = self._prms.expanse(self._expected_result)

        if not (res is None and eres is not None):
            print("Compare the result to expected:")
            print("   Result   = " + short(res))
            msg = "   Expected = " + short(self._expected_result)
            if self._expected_result != eres:
                msg = msg + " -> " + short(eres)
            print(msg)
            self.result.reported = {"expected": eres}

            if eres == res:
                self.result.set(TestValue.SUCCESS, f"Expected result met.")
            else:
                self.result.set(
                    TestValue.FAILURE,
                    f'Expected result not met: expected "{short(eres)}", '
                    f'got "{short(res)}".')
        else:
            # No returned value: compare against the PASS/FAIL status.
            if str(eres).lower() != str(self.result.test_result).lower():
                self.result.set(
                    TestValue.FAILURE,
                    "Expected result not met : {}.".format(short(eres))
                )
            else:
                self.result.set(
                    TestValue.SUCCESS, "Expected result met: {}.".format(short(eres))
                )

    def process_no_fail(self):
        # Treatment of the no_fail parameters
        if self._no_fail is None:
            return

        no_fail_exp = self._prms.expanse(self._no_fail)
        try:
            no_fail = to_bool_strict(no_fail_exp, "'no_fail'")
        except ETUMRuntimeError as e:
            raise ETUMSyntaxError(
                f"'{self.cmd()}' test item named '{self.name()}': {e}",
                self.seqFilename(),
            ) from e
        if no_fail:
            if self.result.test_result == TestValue.FAILURE:
                tm.print_info(f"'no_fail' is True. Test forced to PASS.")
                self.result.test_result = TestValue.SUCCESS

    def post_evaluate(self, post_eval):
        res = self.result.value
        if self.result.value is None:
            res = self.result.test_result
        return post_evaluate(post_eval, res)

    def doc(self) -> str:
        return self._doc

    def _sendStatusStarted(self):
        status = {
            "id": self._id,
            "name": self._name,
            "status": "started",
            "timestamp": self.t0,
        }
        self.status_queue.put(status)

    def _sendStatusFinished(self):
        status = {
            "id": self._id,
            "name": self._name,
            "status": "finished",
            "duration": self.duration,
        }
        self.status_queue.put(status)

    def _sendStatusPaused(self):
        status = {
            "id": self._id,
            "name": self._name,
            "status": "paused",
        }
        self.status_queue.put(status)

    def _abandon_for_jump(self):
        """Bookkeeping of a frame unwound by a jump: balance the report
        level, close the status, no report row."""
        if self.is_container:
            self.report.decLevel()
        self.result.set(TestValue.NORUN, "interrupted by jump")
        self._is_running = False
        self.t1 = tm.timestamp()
        self.duration = self.t1 - self.t0
        self._sendStatusFinished()

    def _breakpoint_hit(self):
        """True if the breakpoint must pause: no condition, condition true,
        or condition unusable (WARN, pause anyway: a missed pause loses the
        debug session, a spurious one costs an F5)."""
        if not self._bp_condition:
            return True
        cond = self._bp_condition
        if "<|" not in cond:
            # Markers are implicit for breakpoint conditions.
            cond = f"<| {cond} |>"
        try:
            c = self._prms.expanse(cond)
        except Exception as e:
            tm.print_warn(f"Breakpoint condition failed on '{self._name}': "
                          f"{e} — pausing anyway.")
            return True
        if isinstance(c, bool):
            return c
        tm.print_warn(f"Breakpoint condition on '{self._name}' is not a "
                      f"boolean ({c!r}) — pausing anyway.")
        return True

    def sendMessage(self, msg):
        status = {"id": self._id, "name": self._name, "message": msg}
        self.status_queue.put(status)

    def isRunning(self):
        return self._is_running

    def isStopped(self):
        return self._is_stopped

    def stop(self):
        self._is_stopped = True

    def addBreakpoint(self, condition=None):
        self._is_breakpoint = True
        self._bp_condition = condition or None

    def delBreakpoint(self):
        self._is_breakpoint = False
        self._bp_condition = None

    def cont(self):
        self._is_paused = False

    def name(self):
        return self._name

    def content(self):
        ret = (
            yaml.dump(
                {self.cmd(): self._dict_item}, allow_unicode=True, sort_keys=False
            )
            if len(self._dict_item) != 0
            else ""
        )
        return ret

    def type(self):
        return self._type.item_name

    def cmd(self):
        return self._type.item_cmd

    def childCount(self):
        return len(self._children)

    def setId(self, id):
        self._id = id

    def id(self):
        return self._id

    def setEnabled(self):
        self.enabled = True

    def _eval_flag(self, raw, origin):
        """Run-time flag: bool as-is, otherwise expanded and coerced."""
        if isinstance(raw, bool):
            return raw
        return to_bool_strict(self._prms.expanse(raw), origin)

    @property
    def _stop_on_failure(self):
        return self._eval_flag(self._stop_on_failure_raw, "'stop_on_failure'")

    @property
    def _execute_on_stop(self):
        return self._eval_flag(self._execute_on_stop_raw, "'execute_on_stop'")

    def executedOnStop(self):
        return self._execute_on_stop

    def addChild(self, child):
        self._children.append(child)

    def hasChildren(self):
        return self.childCount() > 0

    def parent(self):
        return self._parent

    def child(self, index):
        return self._children[index]

    def load(self):
        pass

    def setSeqFilename(self, filename):
        self._seq_filename = filename

    def seqFilename(self):
        return self._seq_filename
