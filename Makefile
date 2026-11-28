# Thin wrapper around tools/repro.py (the tested entry point on Windows is run.ps1).
# GNU make was not available on the machine where the repository was assembled, so these rules are
# a plain mapping to `python tools/repro.py <target>` and have not been executed with make.
#
#   make help        list every target and what it needs
#   make check       static and board-free checks (seconds)
#   make figures     paper data plots, tables and numbers from 7_paper_results/data
#
# PY selects the interpreter (Python 3.11+ for the research targets): by default RGBRN_PYTHON, CF_PYTHON or HWAXI_PYTHON
# when one is set, else python3 (python on Windows) from PATH.  Extra options go to repro.py through ARGS, e.g.
#   make data ARGS="--scale smoke"      make board ARGS="--test per --dry"
# On Windows write paths inside ARGS in the Windows form (drive letter and colon): a Git Bash /e/data path is not
# converted there.
PY_ENV = $(or $(RGBRN_PYTHON),$(CF_PYTHON),$(HWAXI_PYTHON))
PY   ?= $(if $(PY_ENV),"$(PY_ENV)",$(if $(filter Windows_NT,$(OS)),python,python3))
ARGS ?=
R     = $(PY) -B tools/repro.py

.PHONY: help setup env verify manifest assets assets-verify assets-extract check check-full tests smoke \
        data data-smoke data-tgn-af train train-tgn-af eval eval-tgn-af cpp rtl-sim rtl-per cpp-per \
        dse-sim dse-synth synth route build-board build-board-mixed build-board-psfree board-ps board board-ce board-per power mixed \
        figures tables numbers

help:
	$(R) list

setup:
	$(R) setup $(ARGS)
env:
	$(R) env $(ARGS)
verify:
	$(R) verify $(ARGS)
manifest:
	$(R) manifest $(ARGS)
assets:
	$(R) assets $(ARGS)
assets-verify:
	$(R) assets --mode verify $(ARGS)
assets-extract:
	$(R) assets --mode extract $(ARGS)
check:
	$(R) check $(ARGS)
check-full:
	$(R) check --full $(ARGS)
tests:
	$(R) tests $(ARGS)
smoke:
	$(R) smoke $(ARGS)

data:
	$(R) data $(ARGS)
data-smoke:
	$(R) data --scale smoke $(ARGS)
data-tgn-af:
	$(R) data --profile tgn-af $(ARGS)
train:
	$(R) train $(ARGS)
train-tgn-af:
	$(R) train --profile tgn-af $(ARGS)
eval:
	$(R) eval $(ARGS)
eval-tgn-af:
	$(R) eval --profile tgn-af $(ARGS)
cpp:
	$(R) cpp $(ARGS)

rtl-sim:
	$(R) rtl-sim $(ARGS)
rtl-per:
	$(R) rtl-per $(ARGS)
cpp-per:
	$(R) cpp-per $(ARGS)
dse-sim:
	$(R) dse-sim $(ARGS)
dse-synth:
	$(R) dse-synth $(ARGS)
synth:
	$(R) synth $(ARGS)
route:
	$(R) route $(ARGS)
build-board:
	$(R) build-board $(ARGS)
build-board-mixed:
	$(R) build-board --weights mixed $(ARGS)
build-board-psfree:
	$(R) build-board-psfree $(ARGS)
board-ps:
	$(R) board-ps $(ARGS)
board:
	$(R) board $(ARGS)
board-ce:
	$(R) board --test ce $(ARGS)
board-per:
	$(R) board --test per $(ARGS)
power:
	$(R) power $(ARGS)
mixed:
	$(R) mixed $(ARGS)

# one entry point per folder of 6_experiments, e.g.  make exp-ablation ARGS="--run"
exp-%:
	$(R) $@ $(ARGS)

figures:
	$(R) figures $(ARGS)
tables:
	$(R) tables $(ARGS)
numbers:
	$(R) numbers $(ARGS)
