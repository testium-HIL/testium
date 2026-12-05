# TODO

- json_rpc item: no support for messages sent without a request
  (2026-12-03). `JrpcAdapter.receive` drops a frame with `method` and no
  `result`/`error`. Covered for now by a script: `tm.console_read` and
  `tm.add_data`, see `doc/examples/example_console_stream.tum`. To take up
  again if a dedicated action is needed.

- json_rpc item, version 2.0: in `JrpcAdapter.receive`,
  `success = not obj.get("error", None) is None` is true when `error` is
  present. Looks inverted. To confirm with a validation case (2026-12-04).

- Script console calls: a stop request does not interrupt
  `tm.console_read_until`, which ends at its timeout (2026-12-04).
