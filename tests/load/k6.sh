#!/usr/bin/env bash
# Starts a load test of tests/load/ with the k6-operator, then waits for its verdict.
#
#   tests/load/k6.sh start <scenario> [k6 arguments]   create the TestRun
#   tests/load/k6.sh wait <scenario>                   wait, print the summary, exit 0 or 1
#   tests/load/k6.sh run <scenario> [k6 arguments]     both
#   tests/load/k6.sh clean                             delete every TestRun and its pods
#
# The verdict is the exit code of the k6 runner: 0 when every threshold is met, 99 when
# one is not (k6 convention).
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
NAMESPACE=load-testing
# Longest scenario: soak, 30 minutes by default
TIMEOUT_SECONDS="${TIMEOUT_SECONDS:-3600}"

usage() {
  sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'
  exit 2
}

start() {
  local scenario="$1"
  shift
  local k6_args="$*"
  [ -f "$HERE/scripts/$scenario.js" ] || { echo "unknown scenario: $scenario (see tests/load/scripts/)" >&2; exit 2; }

  # The scripts, as a ConfigMap, and the namespace
  kubectl apply -k "$HERE" >/dev/null
  # A TestRun runs once: the previous one of the same scenario is deleted first
  kubectl delete testrun "$scenario" -n "$NAMESPACE" --ignore-not-found --wait=true >/dev/null

  local testid
  testid="$scenario-$(date +%Y%m%d-%H%M%S)"
  sed -e "s|__SCENARIO__|$scenario|g" \
      -e "s|__TESTID__|$testid|g" \
      -e "s|__K6_ARGS__|$k6_args|g" \
      "$HERE/testrun.yaml" | kubectl create -f - >/dev/null
  echo "TestRun $scenario started, testid=$testid (variable \"Test\" of the Grafana dashboards)"
}

wait_verdict() {
  local scenario="$1"
  local deadline=$((SECONDS + TIMEOUT_SECONDS))
  local stage=""

  echo "Waiting for TestRun $scenario..."
  while [ "$SECONDS" -lt "$deadline" ]; do
    stage="$(kubectl get testrun "$scenario" -n "$NAMESPACE" -o jsonpath='{.status.stage}' 2>/dev/null || true)"
    case "$stage" in
      finished | error) break ;;
    esac
    sleep 10
  done
  if [ "$stage" != finished ] && [ "$stage" != error ]; then
    echo "TestRun $scenario not finished after ${TIMEOUT_SECONDS}s (stage: ${stage:-none})" >&2
    exit 1
  fi

  local pod
  pod="$(kubectl get pods -n "$NAMESPACE" -l "k6_cr=$scenario,runner=true" -o jsonpath='{.items[0].metadata.name}' 2>/dev/null || true)"
  if [ -z "$pod" ]; then
    echo "TestRun $scenario: stage $stage, no runner pod (see: kubectl describe testrun $scenario -n $NAMESPACE)" >&2
    exit 1
  fi
  # The end-of-test summary of k6, with the thresholds
  kubectl logs "$pod" -n "$NAMESPACE" | sed -n '/THRESHOLDS/,$p'

  local code
  code="$(kubectl get pod "$pod" -n "$NAMESPACE" -o jsonpath='{.status.containerStatuses[0].state.terminated.exitCode}')"
  case "$code" in
    0) echo "PASS: every threshold of $scenario is met" ;;
    99) echo "FAIL: at least one threshold of $scenario is not met" >&2; exit 1 ;;
    *) echo "ERROR: k6 exited with code ${code:-unknown} (stage $stage)" >&2; exit 1 ;;
  esac
}

case "${1:-}" in
  start) [ $# -ge 2 ] || usage; shift; start "$@" ;;
  wait) [ $# -eq 2 ] || usage; wait_verdict "$2" ;;
  run) [ $# -ge 2 ] || usage; shift; start "$@"; wait_verdict "$1" ;;
  clean) kubectl delete testruns --all -n "$NAMESPACE" --ignore-not-found ;;
  *) usage ;;
esac
