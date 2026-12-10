# Device SQI disabled: server-only quality processing

Supersedes the previous bsqi_templatematch_native_v1 device integration.

- No SQI sources are included in the application build.
- No SQI reset, evaluation, workspace allocation, BLE quality event or SD quality
  event runs on the device. The previous 59,956-byte SQI workspace is not allocated.
- Existing QRS/AF processing continues without a quality gate.
- Legacy BLE/CSV quality slots remain reserved for wire compatibility: score=255,
  status=2 (not computed), rule mask/window/time/HR/RR fields=0, correlation=-1000.
  These values are not server quality results and must not be treated as usable.
- SQI runs in ../../server_size using the original Datta-entry six-feature algorithm.
  It does not return a calibrated good/bad quality decision.
- Historical C SQI sources remain archived in components/sqi_gate, excluded from
  the production build. Experimental accuracy reports are historical only.
- Build and link verification is recorded in SQI_DEVICE_DISABLED.json.
- No automatic device flash is performed.
