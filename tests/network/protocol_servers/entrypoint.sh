#!/bin/bash
# Starts every protocol test server (see Containerfile for the ports). A server
# that fails to start is reported and the others keep running: the test then
# shows which protocol is missing.
start() {
    local name=$1; shift
    "$@" > "/var/log/nrt-$name.log" 2>&1 &
    echo "started $name (pid $!)"
}

/usr/sbin/sshd || echo "FAILED sshd"
slapd -h "ldap:/// ldaps:///" -u openldap -g openldap || echo "FAILED slapd"
dovecot || echo "FAILED dovecot"
smbd --daemon --no-process-group || echo "FAILED smbd"
mosquitto -c /etc/nrt/mosquitto.conf -d || echo "FAILED mosquitto"
pg_ctlcluster 15 main start || echo "FAILED postgresql"
redis-server --port 6379 --bind 0.0.0.0 --protected-mode no --daemonize yes \
    || echo "FAILED redis"
start vsftpd vsftpd /etc/nrt/vsftpd.conf
start vsftpd-implicit vsftpd /etc/nrt/vsftpd_implicit.conf
start tftpd in.tftpd -L -s /srv/tftp -a 0.0.0.0:69 -R 30010:30019 -u nobody
start telnet inetutils-inetd -d /etc/nrt/inetd.conf
start h2c nghttpd --no-tls -d /srv/www 8080
start smtp python3 /etc/nrt/smtp_server.py
start quic python3 /etc/nrt/quic_server.py
echo "protocol servers started"
wait
