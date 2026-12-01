#!/usr/bin/env bash
set -Eeuo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
runner="$repo_root/scripts/k3s-cilium-acceptance.sh"
tmp_dir=$(mktemp -d)
trap 'rm -rf "$tmp_dir"' EXIT
mkdir -p "$tmp_dir/bin"

cat >"$tmp_dir/bin/kubectl" <<'MOCK_KUBECTL'
#!/usr/bin/env bash
set -Eeuo pipefail
printf '%s\n' "$*" >>"$MOCK_KUBECTL_LOG"
args="$*"
case "$args" in
  "--context test config get-contexts -o name")
    printf 'test\n'
    ;;
  "--context test get nodes -o json")
    if [[ "${MOCK_NODE_NOT_READY:-0}" == 1 ]]; then
      printf '{"items":[{"metadata":{"name":"node-a","labels":{"io.cilium.migration/k3s-cilium":"true"}},"status":{"conditions":[{"type":"Ready","status":"False"}]}},{"metadata":{"name":"node-b","labels":{"io.cilium.migration/k3s-cilium":"true"}},"status":{"conditions":[{"type":"Ready","status":"True"}]}}]}\n'
    else
      printf '{"items":[{"metadata":{"name":"node-a","labels":{"io.cilium.migration/k3s-cilium":"true"}},"status":{"conditions":[{"type":"Ready","status":"True"}]}},{"metadata":{"name":"node-b","labels":{"io.cilium.migration/k3s-cilium":"true"}},"status":{"conditions":[{"type":"Ready","status":"True"}]}}]}\n'
    fi
    ;;
  "--context test -n kube-system rollout status daemonset/cilium --timeout=90s")
    ;;
  "--context test create namespace "*)
    touch "$MOCK_NAMESPACE_EXISTS"
    printf '{"metadata":{"uid":"original"}}\n'
    [[ "${MOCK_CREATE_FAILED:-0}" != 1 ]] || exit 1
    ;;
  "--context test -n "*" apply -k "*)
    ;;
  "--context test -n "*" rollout status deployment/cilium-acceptance-client --timeout=120s")
    ;;
  "--context test -n "*" rollout status deployment/cilium-acceptance-server --timeout=120s")
    ;;
  "--context test -n "*" get pods -l app.kubernetes.io/part-of=cilium-acceptance -o json")
    if [[ "${MOCK_SAME_NODE:-0}" == 1 ]]; then
      printf '{"items":[{"metadata":{"labels":{"app.kubernetes.io/name":"cilium-acceptance-client"}},"spec":{"nodeName":"node-a"}},{"metadata":{"labels":{"app.kubernetes.io/name":"cilium-acceptance-server"}},"spec":{"nodeName":"node-a"}}]}\n'
    else
      printf '{"items":[{"metadata":{"labels":{"app.kubernetes.io/name":"cilium-acceptance-client"}},"spec":{"nodeName":"node-a"}},{"metadata":{"labels":{"app.kubernetes.io/name":"cilium-acceptance-server"}},"spec":{"nodeName":"node-b"}}]}\n'
    fi
    ;;
  "--context test -n "*" exec deployment/cilium-acceptance-client -- wget "*)
    if [[ "${MOCK_FAIL_PROBE:-0}" == 1 ]]; then
      exit 1
    fi
    printf 'cilium-acceptance-ok\n'
    ;;
  "--context test -n "*" get pods -l app.kubernetes.io/name=cilium-acceptance-server -o jsonpath={.items[0].status.podIP}")
    printf '10.0.0.10'
    ;;
  "--context test --request-timeout=15s delete --raw /api/v1/namespaces/"*" -f -")
    jq -e '.preconditions == {uid:"original",resourceVersion:"101"}' >/dev/null
    [[ "${MOCK_RV_CONFLICT:-0}" != 1 ]] || exit 1
    if [[ "${MOCK_FAIL_CLEANUP:-0}" != 1 ]]; then
      rm -f "$MOCK_NAMESPACE_EXISTS"
    else
      exit 1
    fi
    ;;
  "--context test get namespace "*" --ignore-not-found -o json --request-timeout=5s")
    [[ "${MOCK_LOOKUP_FAILED:-0}" != 1 ]] || exit 1
    if [[ "${MOCK_VERIFY_FAILED:-0}" == 1 && ! -f "$MOCK_NAMESPACE_EXISTS" ]]; then
      exit 1
    fi
    if [[ -f "$MOCK_NAMESPACE_EXISTS" ]]; then
      uid=original
      [[ "${MOCK_REPLACED:-0}" != 1 ]] || uid=replacement
      printf '{"metadata":{"uid":"%s","resourceVersion":"101"}}\n' "$uid"
    fi
    ;;
  *)
    printf 'Unexpected kubectl invocation: %s\n' "$args" >&2
    exit 99
    ;;
esac
MOCK_KUBECTL
chmod +x "$tmp_dir/bin/kubectl"

run_case() {
  local name="$1"
  shift
  local case_dir="$tmp_dir/$name"
  mkdir -p "$case_dir"
  export PATH="$tmp_dir/bin:$PATH"
  export MOCK_KUBECTL_LOG="$case_dir/kubectl.log"
  export MOCK_NAMESPACE_EXISTS="$case_dir/namespace-exists"
  : >"$MOCK_KUBECTL_LOG"
  rm -f "$MOCK_NAMESPACE_EXISTS"
  env "$@" "$runner" --context test >"$tmp_dir/$name.out" 2>&1
}

expect_fail() {
  local name="$1"
  shift
  if run_case "$name" "$@"; then
    printf 'Expected case to fail: %s\n' "$name" >&2
    return 1
  fi
}

run_case success
if [[ -e "$tmp_dir/success/namespace-exists" ]]; then
  printf 'Success case left its namespace behind.\n' >&2
  exit 1
fi
if ! grep -q 'PASS service DNS and ClusterIP' "$tmp_dir/success.out"; then
  printf 'Success case did not report the Service check.\n' >&2
  exit 1
fi
if ! grep -q 'PASS direct Pod IP' "$tmp_dir/success.out"; then
  printf 'Success case did not report the Pod-IP check.\n' >&2
  exit 1
fi
if ! grep -q 'PASS cleanup namespace absent' "$tmp_dir/success.out"; then
  printf 'Success case did not confirm namespace cleanup.\n' >&2
  exit 1
fi
if ! grep -q 'PASS cross-node placement' "$tmp_dir/success.out"; then
  printf 'Success case did not confirm cross-node placement.\n' >&2
  exit 1
fi

expect_fail same_node MOCK_SAME_NODE=1
if [[ -e "$tmp_dir/same_node/namespace-exists" ]]; then
  printf 'Same-node failure case left its namespace behind.\n' >&2
  exit 1
fi
if ! grep -q 'not on distinct nodes' "$tmp_dir/same_node.out"; then
  printf 'Same-node failure was not reported.\n' >&2
  exit 1
fi

expect_fail probe_failure MOCK_FAIL_PROBE=1
if [[ -e "$tmp_dir/probe_failure/namespace-exists" ]]; then
  printf 'Probe failure case left its namespace behind.\n' >&2
  exit 1
fi
if ! grep -q 'delete --raw' "$tmp_dir/probe_failure/kubectl.log"; then
  printf 'Probe failure case did not attempt namespace cleanup.\n' >&2
  exit 1
fi

for fault in CREATE_FAILED REPLACED LOOKUP_FAILED RV_CONFLICT; do
  expect_fail "$fault" "MOCK_$fault=1"
  [[ -e "$tmp_dir/$fault/namespace-exists" ]]
  deletes=$(awk '/ delete / { count++ } END { print count+0 }' "$tmp_dir/$fault/kubectl.log")
  if [[ "$fault" == RV_CONFLICT ]]; then
    [[ "$deletes" == 1 ]]
  else
    [[ "$deletes" == 0 ]]
  fi
done

expect_fail verification_failure MOCK_VERIFY_FAILED=1
[[ ! -e "$tmp_dir/verification_failure/namespace-exists" ]]
if grep -q 'PASS cleanup namespace absent' "$tmp_dir/verification_failure.out"; then
  printf 'Runner reported cleanup success despite a failed verification lookup.\n' >&2
  exit 1
fi

expect_fail cleanup_failure MOCK_FAIL_CLEANUP=1
if [[ ! -e "$tmp_dir/cleanup_failure/namespace-exists" ]]; then
  printf 'Cleanup failure case did not preserve the simulated leaked namespace.\n' >&2
  exit 1
fi
if ! grep -q 'Cleanup failed' "$tmp_dir/cleanup_failure.out"; then
  printf 'Cleanup failure case was not reported.\n' >&2
  exit 1
fi

expect_fail node_not_ready MOCK_NODE_NOT_READY=1
if grep -q 'create namespace' "$tmp_dir/node_not_ready/kubectl.log"; then
  printf 'Readiness gate created test resources before refusing.\n' >&2
  exit 1
fi

export PATH="$tmp_dir/bin:$PATH"
export MOCK_KUBECTL_LOG="$tmp_dir/missing_context.kubectl.log"
if "$runner" >"$tmp_dir/missing_context.out" 2>&1; then
  printf 'Runner accepted a missing kubeconfig context.\n' >&2
  exit 1
fi
if [[ -s "$MOCK_KUBECTL_LOG" ]]; then
  printf 'Runner contacted kubectl without an explicit context.\n' >&2
  exit 1
fi

printf 'PASS success path cleans up and reports both checks\n'
printf 'PASS probe failure still cleans up its namespace\n'
printf 'PASS cleanup failure is reported and returns failure\n'
printf 'PASS unhealthy nodes fail before creating test resources\n'
