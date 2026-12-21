function hermes-down --description "Stop the Hermes gateway and disable it until hermes-up"
    set -l label (_hermes_resolve)
    if test $status -eq 0
        launchctl bootout gui/(id -u)/$label 2>/dev/null
        launchctl disable gui/(id -u)/$label
    end
    # Sweep orphans: the gateway can be launched outside launchd (e.g. hermes gateway run)
    pkill -f "hermes gateway run" 2>/dev/null
    echo "Hermes gateway stopped and disabled (survives login until hermes-up)"
end
