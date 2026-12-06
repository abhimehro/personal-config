function hermes-up --description "Enable and start the Hermes gateway (launchd-managed)"
    set -l label (_hermes_resolve)
    if test $status -ne 0
        echo "No Hermes LaunchAgent plist found - run: hermes gateway install" >&2
        return 1
    end
    launchctl enable gui/(id -u)/$label
    if not launchctl print gui/(id -u)/$label >/dev/null 2>&1
        launchctl bootstrap gui/(id -u) "$_hermes_plist"
    end
    launchctl kickstart -k gui/(id -u)/$label
    and echo "Hermes gateway started ($label, launchd-managed)"
end
