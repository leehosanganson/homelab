{ writeShellApplication, coreutils }:
# Waits until no agent is working, for 50 minutes at most.
writeShellApplication {
  name = "factory-wait-quiet";
  runtimeInputs = [ coreutils ];
  text = ''
    # The Worker alone in its group means no agent and no Git command. One quiet minute also covers the last report.
    procs=/sys/fs/cgroup/system.slice/factory-worker-main.service/cgroup.procs
    quiet=0
    for _ in $(seq 3000); do
      if [[ ! -e $procs ]] || (( $(wc -l < "$procs") <= 1 )); then quiet=$((quiet + 1)); else quiet=0; fi
      (( quiet < 60 )) || exit 0
      sleep 1
    done
    exit 1
  '';
}
