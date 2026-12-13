# Source attribution

Paper: Orphanidou et al., 2015, Signal-quality indices for the electrocardiogram and photoplethysmogram: derivation and applications to wireless monitoring. DOI: 10.1109/JBHI.2014.2338351.

The template-matching implementation is Peter H Charlton and the BSP Book team's notebook, pinned revision 227b247c0c235aeae5bea74ace38c2c405b9367d. Website attribution/license: CC BY 4.0, https://peterhcharlton.github.io/bsp-book/tutorial/notebooks/signal-quality-assessment.html and https://creativecommons.org/licenses/by/4.0/ . Original notebook bytes are preserved.

Hamilton detector: original method from py-ecg-detectors 1.3.5, Copyright 2019-2023 Luis Howell & Bernd Porr, GPLv3 (included). Original module bytes are preserved. Only the unchanged Hamilton method is executed, with a minimal object supplying its fs field; unused detector imports are not executed.

Adapter authorship: local integration code loads verified original function definitions, serializes calls to bind the notebook's global fs, guards invalid/constant inputs and exposes diagnostics. No threshold tuning, training, quantization or new quality rules. Undefined source operations report unavailable. NumPy/SciPy are the only numerical runtime dependencies.

Scope: HR/QRS usability, not diagnostic morphology. Original feasibility checks can reject genuine arrhythmia. SQI never gates the deployed AF/LR pipeline. Positive amplitude scaling and DC offset do not require calibration; sign reversal is not guaranteed invariant.
