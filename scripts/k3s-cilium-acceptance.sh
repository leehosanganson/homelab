#!/usr/bin/env bash
set -Eeuo pipefail

usage() {
  printf 'Usage: %s --context KUBECONFIG_CONTEXT\n' "${0##*/}"
}

context=""
while (($#)); do
  case "$1" in
    --context)
      if (($# < 2)) || [[ -z "$2" ]]; then
        usage >&2
        exit 2
      fi
      context="$2"
      shift 2
      ;;
    --help|-h)
      usage
      exit 0
      ;;
    *)
      usage >&2
      exit 2
      ;;
  esac
done

if [[ -z "$context" ]]; then
  usage >&2
  exit 2
fi

for command in kubectl jq; do
  if ! command -v "$command" >/dev/null 2>&1; then
    printf 'Required command not found: %s\n' "$command" >&2
    exit 1
  fi
done

kubectl=(kubectl --context "$context")
if ! "${kubectl[@]}" config get-contexts -o name | grep -Fxq -- "$context"; then
  printf 'Kubeconfig context does not exist: %s\n' "$context" >&2
  exit 1
fi

node_state=$("${kubectl[@]}" get nodes -o json)
if ! jq -e '
  (.items | length > 0) and
  all(.items[];
    .metadata.labels["io.cilium.migration/k3s-cilium"] == "true" and
    any(.status.conditions[]; .type == "Ready" and .status == "True")
  )
' <<<"$node_state" >/dev/null; then
  printf 'Refusing to run: every node must be Ready and labeled for Cilium.\n' >&2
  jq -r '.items[] | [.metadata.name, (.metadata.labels["io.cilium.migration/k3s-cilium"] // "unlabeled"), ([.status.conditions[] | select(.type == "Ready") | .status][0] // "unknown")] | @tsv' <<<"$node_state" >&2
  exit 1
fi

schedulable_nodes=$(jq '[.items[] | select(.spec.unschedulable != true)] | length' <<<"$node_state")
if ((schedulable_nodes < 2)); then
  printf 'Refusing to run: two schedulable nodes are required to test cross-node traffic.\n' >&2
  exit 1
fi

"${kubectl[@]}" -n kube-system rollout status daemonset/cilium --timeout=90s

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
manifest_dir="$repo_root/kubernetes/apps/tests/cilium-acceptance/overlays/test"
namespace="cilium-check-$(date -u +%Y%m%d%H%M%S)-$$"
namespace_created=0

cleanup() {
  status=$?
  trap - EXIT INT TERM
  if ((namespace_created)); then
    if ! delete_output=$("${kubectl[@]}" delete namespace "$namespace" --wait=true --timeout=90s 2>&1); then
      printf 'Namespace delete request returned an error: %s\n' "$delete_output" >&2
    fi
    if namespace_state=$("${kubectl[@]}" get namespace "$namespace" --ignore-not-found -o name); then
      if [[ -n "$namespace_state" ]]; then
        printf 'Cleanup failed: namespace %s still exists.\n' "$namespace" >&2
        status=1
      else
        printf 'PASS cleanup namespace absent: %s\n' "$namespace"
      fi
    else
      printf 'Cleanup failed: could not verify namespace %s removal.\n' "$namespace" >&2
      status=1
    fi
  fi
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

"${kubectl[@]}" create namespace "$namespace"
namespace_created=1
"${kubectl[@]}" -n "$namespace" apply -k "$manifest_dir"
"${kubectl[@]}" -n "$namespace" rollout status deployment/cilium-acceptance-client --timeout=120s
"${kubectl[@]}" -n "$namespace" rollout status deployment/cilium-acceptance-server --timeout=120s

pod_state=$("${kubectl[@]}" -n "$namespace" get pods -l app.kubernetes.io/part-of=cilium-acceptance -o json)
client_node=$(jq -r '.items[] | select(.metadata.labels["app.kubernetes.io/name"] == "cilium-acceptance-client") | .spec.nodeName' <<<"$pod_state")
server_node=$(jq -r '.items[] | select(.metadata.labels["app.kubernetes.io/name"] == "cilium-acceptance-server") | .spec.nodeName' <<<"$pod_state")
if [[ -z "$client_node" || -z "$server_node" || "$client_node" == "$server_node" ]]; then
  printf 'Refusing to claim cross-node coverage: client and server are not on distinct nodes.\n' >&2
  exit 1
fi
printf 'PASS cross-node placement: client=%s server=%s\n' "$client_node" "$server_node"

service_url="http://cilium-acceptance-server.${namespace}.svc.cluster.local:8080/healthz"
service_result=$("${kubectl[@]}" -n "$namespace" exec deployment/cilium-acceptance-client -- wget -qO- -T 5 "$service_url")
if [[ "$service_result" != "cilium-acceptance-ok" ]]; then
  printf 'Service DNS/ClusterIP check returned unexpected content: %s\n' "$service_result" >&2
  exit 1
fi
printf 'PASS service DNS and ClusterIP: %s\n' "$service_url"

server_pod_ip=$("${kubectl[@]}" -n "$namespace" get pods \
  -l app.kubernetes.io/name=cilium-acceptance-server \
  -o jsonpath='{.items[0].status.podIP}')
if [[ -z "$server_pod_ip" ]]; then
  printf 'Could not find the acceptance server Pod IP.\n' >&2
  exit 1
fi
pod_url="http://${server_pod_ip}:8080/healthz"
pod_result=$("${kubectl[@]}" -n "$namespace" exec deployment/cilium-acceptance-client -- wget -qO- -T 5 "$pod_url")
if [[ "$pod_result" != "cilium-acceptance-ok" ]]; then
  printf 'Direct Pod-IP check returned unexpected content: %s\n' "$pod_result" >&2
  exit 1
fi
printf 'PASS direct Pod IP: %s\n' "$pod_url"
printf 'Allowed-path checks passed. No denied-traffic or NetworkPolicy enforcement tests were run.\n'
