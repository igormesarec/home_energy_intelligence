# Continuous last-known-state Ecodan allocation

In integration options under **Data quality**, enable **Enable continuous last-known-state Ecodan allocation**. It is off by default. The integration records the activation time; earlier intervals and stored history are not rewritten. Recorder supplies the latest retained actual state at the interval boundary, including `unknown` and `unavailable` states. If no preceding state can be established, electricity remains unknown. Explicit unavailable or unsupported states interrupt carry-forward until a later supported state.

Fresh supported observations use the existing 60-minute confirmed-evidence rule. Later heating and DHW electricity is provisional and has no age expiry. Provisional classifications are not evidence of physical operating accuracy, cannot enter canonical heating or DHW, and cannot qualify for Primary COP. Missing power is never invented and the signed meter residual stays visible. The 1% indicator concerns electrical reconciliation only.

To stop future continuous allocation, disable the option and save. This does not undo or rewrite existing records. Earlier installations may also have the separate legacy provisional estimator enabled; disable that option as well to return to its off state. No historical processing or recovery is initiated by changing these settings.
