# Operational Ecodan mode estimator

The optional estimator is disabled by default. In integration options, Data quality, enable **Enable provisional Ecodan mode estimator** and set **Maximum estimated mode age** (default 120 minutes, minimum 60). The integration records the activation time; earlier intervals continue using existing processing. Fresh mode observations are confirmed for 60 minutes; recognized heating/DHW observations may support an estimate until the configured limit. Boundary observations with unknown original timestamps, missing, unavailable and over-age states stay unknown. A Home Assistant report alone does not establish a fresh device observation.

Estimated values are provisional. They do not establish physical classification accuracy or qualify for Primary COP. The operational meter reconciliation indicator compares the signed raw residual with 1% of measured electricity, with a 0.001 kWh minimum tolerance for tiny intervals. It does not relax verified completeness requirements.

To stop future estimates, disable the option and save. Existing stored intervals remain unchanged. No historical processing is started automatically by enabling or disabling this option.
