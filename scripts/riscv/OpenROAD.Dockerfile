# Reuse the same physical views on Apple Silicon without emulating the placer.
FROM --platform=linux/amd64 openroad/orfs@sha256:cc53632c3176fcff740066ca2a1f1af0039baf16bfb5a71b9d0d17411633b0e4 AS views
FROM nixos/nix@sha256:12459c31b68a7ee23fd5bfc5495529db296bfacbb5f4d4c224355d19199e2e15
ENV OPENROAD=/nix/store/wjgk96yggc39h35hyv6k5ipx7hmr6bp9-openroad-26Q4
RUN nix-store --realise "$OPENROAD" --option max-jobs 0 && "$OPENROAD/bin/openroad" -version
COPY --from=views /OpenROAD-flow-scripts/flow/platforms/nangate45 /OpenROAD-flow-scripts/flow/platforms/nangate45
