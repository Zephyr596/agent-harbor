.PHONY: check check-source

export PYTHONDONTWRITEBYTECODE := 1

check:
	python3 tools/update-checksums.py --check
	$(MAKE) check-source

check-source:
	python3 tools/verify.py --static
	python3 tools/check-static.py
	python3 -m unittest discover -s tests -v
	node --input-type=module --check < desktop/ime/selkies-core.js
	node --check desktop/notifications/client.js
	node --check desktop/notifications/controls.js
	node --check tools/check-controls-browser.cjs
	node --check tools/check-desktop-browser.cjs
	node --check mac/Setup.js
	node --check mac/Dashboard.js
	node --check mac/Keyring.js
	node --test tests/*.test.cjs
	sh -n firewall/start.sh
	sh -n firewall/check.sh
	sh -n mac/Harbor.command
	sh -n mac/Launch.sh
	sh -n mac/Check-Egress.command
	sh -n mac/Stop-Harbor.command
	bash -n desktop/svc-de-run
	bash -n desktop/svc-selkies-run
	bash -n desktop/svc-pulseaudio-run
	bash -n desktop/audio/pulse-supervisor.sh
	bash -n tools/install-guest-tools.sh
	bash -n tools/install-secret-service.sh
	sh -n seed/home/.local/bin/sandbox-secret-service
	sh -n seed/home/.local/bin/sandbox-claude-desktop
	bash -n seed/home/.local/lib/sandbox-links/xdg-open
	bash -n desktop/notifications/init.sh
