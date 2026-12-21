function hermes-status --description "Show launchd state, PID, and listening ports of the Hermes gateway"
    set -l label (_hermes_resolve)
    if test $status -eq 0; and launchctl print gui/(id -u)/$label >/dev/null 2>&1
        launchctl print gui/(id -u)/$label | string match -r "^\\t(?:state|pid|runs) =.*"
    else
        echo "launchd: not loaded (booted out or disabled)"
    end
    # The listener lives on a grandchild process, so match the launchd job's whole tree
    set -l pids
    if test -n "$label"; and launchctl print gui/(id -u)/$label >/dev/null 2>&1
        set -l root (launchctl print gui/(id -u)/$label | string match -r "^\tpid = .*" | string replace -r '.*= ' '')
        if test -n "$root"
            set pids $root (pgrep -P $root)
            for child in (pgrep -P $root)
                set pids $pids (pgrep -P $child)
            end
        end
    end
    if test (count $pids) -gt 0
        echo "gateway: PID "(string join ", " $pids)
        echo "listening on:"
        lsof -nP -a -p (string join "," $pids) -iTCP -sTCP:LISTEN 2>/dev/null | awk "/LISTEN/ {print \"  \" \$9}" | sort -u
    else
        echo "process: not running"
    end
end
