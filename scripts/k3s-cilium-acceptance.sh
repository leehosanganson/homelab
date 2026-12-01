#!/usr/bin/env bash
set -Eeuo pipefail

usage() {
  printf 'Usage: %s --context KUBECONFIG_CONTEXT [--connectivity-only]\n' "${0##*/}"
}

context=""
verify_mini_qr=1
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
    --connectivity-only)
      verify_mini_qr=0
      shift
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
    any(.status.conditions[]; .type == "Ready" and .status == "True")
  )
' <<<"$node_state" >/dev/null; then
  printf 'Refusing to run: every node must be Ready.\n' >&2
  jq -r '.items[] | [.metadata.name, ([.status.conditions[] | select(.type == "Ready") | .status][0] // "unknown")] | @tsv' <<<"$node_state" >&2
  exit 1
fi

cilium_nodes=$("${kubectl[@]}" get ciliumnodes -o json)
node_names=$(jq -c '[.items[].metadata.name]' <<<"$node_state")
if ! jq -e --argjson nodes "$node_names" '
  [.items[].metadata.name] as $managed |
  all($nodes[]; . as $name | $managed | index($name) != null)
' <<<"$cilium_nodes" >/dev/null; then
  printf 'Refusing to run: every node must have a CiliumNode resource.\n' >&2
  exit 1
fi
policy_config=$("${kubectl[@]}" -n kube-system get configmap cilium-config -o json)
if ! jq -e '.data["enable-policy"] == "default"' <<<"$policy_config" >/dev/null; then
  printf 'Refusing to run: Cilium policy enforcement must be default.\n' >&2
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
if ((verify_mini_qr)); then
  manifest_dir="${manifest_dir%/test}/mini-qr"
fi
namespace="cilium-check-$(date -u +%Y%m%d%H%M%S)-$$"
namespace_uid=""

cleanup_namespace() {
  local state uid rv options attempt
  [[ -n "$namespace_uid" ]] || return 1
  state=$("${kubectl[@]}" get namespace "$namespace" --ignore-not-found -o json --request-timeout=5s) || return 1
  if [[ -n "$state" ]]; then
    uid=$(jq -er '.metadata.uid | strings | select(length > 0)' <<<"$state") || return 1
    [[ "$uid" == "$namespace_uid" ]] || return 1
    rv=$(jq -er '.metadata.resourceVersion | strings | select(length > 0)' <<<"$state") || return 1
    options=$(jq -cn --arg uid "$uid" --arg rv "$rv" '{apiVersion:"v1",kind:"DeleteOptions",preconditions:{uid:$uid,resourceVersion:$rv}}') || return 1
    "${kubectl[@]}" --request-timeout=15s delete --raw "/api/v1/namespaces/$namespace" -f - <<<"$options" >/dev/null || return 1
    for ((attempt = 0; attempt < 90; attempt++)); do
      state=$("${kubectl[@]}" get namespace "$namespace" --ignore-not-found -o json --request-timeout=5s) || return 1
      [[ -n "$state" ]] || break
      uid=$(jq -er '.metadata.uid | strings' <<<"$state") || return 1
      [[ "$uid" == "$namespace_uid" ]] || return 1
      sleep 1
    done
    [[ -z "$state" ]] || return 1
  fi
  printf 'PASS cleanup namespace absent: %s\n' "$namespace"
}

cleanup() {
  local status=$?
  trap - EXIT INT TERM
  if ! cleanup_namespace; then
    printf 'Cleanup failed or was unsafe for namespace %s (confirmed UID: %s).\n' "$namespace" "${namespace_uid:-unknown}" >&2
    status=1
  fi
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

printf 'Creating namespace: %s\n' "$namespace"
created=$("${kubectl[@]}" create namespace "$namespace" -o json)
namespace_uid=$(jq -er '.metadata.uid | strings | select(length > 0)' <<<"$created")
printf 'Created namespace %s (UID: %s)\n' "$namespace" "$namespace_uid"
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
if ((!verify_mini_qr)); then
  printf 'Connectivity-only checks passed. NetworkPolicy denial checks were skipped.\n'
fi

if ((verify_mini_qr)); then
  client_identity() {
    "${kubectl[@]}" -n "$namespace" get pods -l app.kubernetes.io/part-of=cilium-acceptance -o json |
      jq -ce '[.items[] | select(.metadata.labels["app.kubernetes.io/name"] == "cilium-acceptance-client" and .metadata.deletionTimestamp == null and .spec.hostNetwork != true and any(.status.conditions[]?; .type == "Ready" and .status == "True")) | {name:.metadata.name,uid:.metadata.uid,node:.spec.nodeName}] | select(length == 1) | .[0] | select(all(.[]; type == "string" and length > 0))'
  }
  client_snapshot=$(client_identity)
  client_pod=$(jq -r '.name' <<<"$client_snapshot")
  client_node=$(jq -r '.node' <<<"$client_snapshot")
  mini_qr_policy=$("${kubectl[@]}" -n utility get networkpolicy mini-qr-ingress -o json)
  if ! jq -e '
    .spec.podSelector.matchLabels.app == "mini-qr" and
    (.spec.policyTypes | index("Ingress") != null) and
    (.spec.ingress | length == 1) and
    (.spec.ingress[0].from | length == 1) and
    (.spec.ingress[0].ports | length == 1) and
    .spec.ingress[0].ports[0].protocol == "TCP" and
    .spec.ingress[0].ports[0].port == 8080 and
    .spec.ingress[0].from[0].namespaceSelector.matchLabels["kubernetes.io/metadata.name"] == "kube-system" and
    .spec.ingress[0].from[0].podSelector.matchLabels["app.kubernetes.io/name"] == "traefik" and
    .spec.ingress[0].from[0].podSelector.matchLabels["app.kubernetes.io/instance"] == "traefik-kube-system"
  ' <<<"$mini_qr_policy" >/dev/null; then
    printf 'Refusing Mini-QR deny check: its ingress policy does not match the expected Traefik-only rule.\n' >&2
    exit 1
  fi
  service_identity() {
    "${kubectl[@]}" -n utility get service mini-qr -o json |
      jq -ce 'select(.metadata.uid and (.spec.ports | map({port,targetPort,protocol})) == [{port:8080,targetPort:8080,protocol:"TCP"}] and .spec.selector == {app:"mini-qr"}) | {uid:.metadata.uid,ip:.spec.clusterIP}'
  }
  service_snapshot=$(service_identity)
  mini_qr_service_ip=$(jq -r '.ip' <<<"$service_snapshot")
  service_uid=$(jq -r '.uid' <<<"$service_snapshot")
  ready_mini_qr_targets() {
    "${kubectl[@]}" -n utility get endpointslices -l kubernetes.io/service-name=mini-qr -o json |
      jq -ce --arg uid "$service_uid" '
        select(all(.items[]; any(.metadata.ownerReferences[]?; .kind == "Service" and .uid == $uid) and .addressType == "IPv4" and (.ports | length == 1) and .ports[0].port == 8080 and .ports[0].protocol == "TCP")) |
        [.items[].endpoints[] | select(.conditions.ready == true)] |
        select(length == 1 and all(.[]; .targetRef.kind == "Pod" and .targetRef.namespace == "utility" and .targetRef.name and .targetRef.uid and .conditions.terminating != true and (.addresses | length == 1))) |
        map({ip:.addresses[0],node:.nodeName,uid:.targetRef.uid,name:.targetRef.name})
      '
  }
  backend_identity() {
    "${kubectl[@]}" -n utility get pod "$backend_name" -o json |
      jq -ce 'select(.metadata.labels.app == "mini-qr" and .metadata.deletionTimestamp == null and any(.status.conditions[]?; .type == "Ready" and .status == "True")) | {ip:.status.podIP,node:.spec.nodeName,uid:.metadata.uid,name:.metadata.name}'
  }
  mini_qr_targets=$(ready_mini_qr_targets)
  backend=$(jq -ce 'select(length == 1) | .[0] | select(all(.[]; type == "string" and length > 0))' <<<"$mini_qr_targets")
  backend_name=$(jq -r '.name' <<<"$backend")
  [[ $(backend_identity) == "$backend" ]] || { printf 'Mini-QR backend identity did not match the EndpointSlice.\n' >&2; exit 1; }
  mini_qr_pod_ip=$(jq -r '.ip' <<<"$backend")
  mini_qr_node=$(jq -r '.node' <<<"$backend")
  traefik_pods=$("${kubectl[@]}" -n kube-system get pods -l app.kubernetes.io/name=traefik,app.kubernetes.io/instance=traefik-kube-system -o json)
  traefik_pod=$(jq -r --arg mini_qr_node "$mini_qr_node" '[.items[] | select(.spec.hostNetwork != true and .spec.nodeName != $mini_qr_node) | select(any(.status.conditions[]; .type == "Ready" and .status == "True"))][0].metadata.name // ""' <<<"$traefik_pods")
  traefik_node=$(jq -r --arg pod "$traefik_pod" '.items[] | select(.metadata.name == $pod) | .spec.nodeName' <<<"$traefik_pods")
  if [[ -z "$mini_qr_pod_ip" || -z "$mini_qr_node" ]]; then
    printf 'Refusing Mini-QR deny check: ready endpoint has no Pod IP or node name.\n' >&2
    exit 1
  fi
  if [[ -z "$traefik_pod" || -z "$traefik_node" || "$client_node" == "$mini_qr_node" ]]; then
    printf 'Mini-QR check requires both sources to be cross-node.\n' >&2
    exit 1
  fi
  for address in "$mini_qr_service_ip" "$mini_qr_pod_ip"; do
    if [[ ! "$address" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
      printf 'Mini-QR check requires numeric IPv4 addresses.\n' >&2
      exit 1
    fi
  done
  client_tcp_probe() {
    "${kubectl[@]}" --request-timeout=15s -n "$namespace" exec -i "$client_pod" -c tcp-probe -- python3 - "$1" 8080 < "$repo_root/scripts/cilium_tcp_probe.py"
  }
  mini_qr_controls() {
    local address result
    result=$(client_tcp_probe "$server_pod_ip") || return 1
    [[ "$result" == connected ]] || return 1
    for address in "$mini_qr_service_ip" "$mini_qr_pod_ip"; do
      "${kubectl[@]}" --request-timeout=15s -n kube-system exec "$traefik_pod" -- nc -z -w 3 "$address" 8080 || return 1
    done
  }
  if ! mini_qr_controls; then
    printf 'Mini-QR TCP positive controls failed.\n' >&2
    exit 1
  fi
  for address in "$mini_qr_service_ip" "$mini_qr_pod_ip"; do
    if ! outcome=$(client_tcp_probe "$address"); then
      outcome=exec-error
    fi
    case "$outcome" in
      timeout) ;;
      connected) printf 'FAIL: unauthorized TCP reached Mini-QR at %s.\n' "$address" >&2; exit 1 ;;
      *) printf 'Mini-QR TCP check inconclusive for %s: %s\n' "$address" "$outcome" >&2; exit 1 ;;
    esac
  done
  if ! mini_qr_controls; then
    printf 'Mini-QR TCP positive controls failed after the timeout checks.\n' >&2
    exit 1
  fi
  if [[ $(client_identity) != "$client_snapshot" ]]; then
    printf 'Mini-QR TCP check inconclusive: the client changed during testing.\n' >&2
    exit 1
  fi
  current_targets=$(ready_mini_qr_targets)
  if [[ "$current_targets" != "$mini_qr_targets" || $(service_identity) != "$service_snapshot" || $(backend_identity) != "$backend" ]]; then
    printf 'Mini-QR TCP check inconclusive: the ready endpoint changed during testing.\n' >&2
    exit 1
  fi
  printf 'PASS: unauthorized Mini-QR TCP connections timed out through Service and Pod IPs.\n'
fi
