# ZenPos Oracle Cloud (OCI) VPS Deployment Guide

This guide covers deploying ZenPos on an Oracle Cloud Infrastructure (OCI) Ubuntu Always Free Tier VPS.

---

## Step 1: Firewall & Port Configuration (OCI Dashboard)
In your Oracle Cloud console, go to **Networking > Virtual Cloud Networks > your VCN > Security Lists > Default Security List**, and add **Ingress Rules** for:
- Port `80` (HTTP) — Source `0.0.0.0/0`
- Port `443` (HTTPS) — Source `0.0.0.0/0`

On the VPS itself, open ports via UFW (if enabled):
```bash
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw allow OpenSSH
sudo ufw enable
```

---

## Step 2: Install System Dependencies
SSH into your Oracle Cloud instance and install Python, Node.js, PostgreSQL, and Nginx:
```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y python3-pip python3-venv postgresql postgresql-contrib nginx git curl
```

---

## Step 3: Setup PostgreSQL Database
Switch to the postgres user and create the database and user:
```bash
sudo -i -u postgres psql
```
Inside the psql shell, run:
```sql
CREATE DATABASE zenpos_db;
CREATE USER zenpos_user WITH PASSWORD 'YOUR_SECURE_PASSWORD';
ALTER ROLE zenpos_user SET client_encoding TO 'utf8';
ALTER ROLE zenpos_user SET default_transaction_isolation TO 'read committed';
ALTER ROLE zenpos_user SET timezone TO 'UTC';
GRANT ALL PRIVILEGES ON DATABASE zenpos_db TO zenpos_user;
\q
```

---

## Step 4: Clone Repository & Configure Environment
Clone your repository and set up the backend environment:
```bash
cd /home/ubuntu
git clone https://github.com/Manu-del-source/ZenPos.git zenpos
cd zenpos

# Setup Backend Virtual Environment
cd apps/api
python3 -m venv venv
source venv/bin/activate
pip install -r requirements/base.txt gunicorn psycopg2-binary

# Create production .env file
cat << EOF > .env
DJANGO_DEBUG=False
DJANGO_SECRET_KEY=$(python3 -c 'import secrets; print(secrets.token_urlsafe(50))')
DJANGO_ALLOWED_HOSTS=your_domain_or_ip_here
DATABASE_URL=postgres://zenpos_user:YOUR_SECURE_PASSWORD@localhost:5432/zenpos_db
MPESA_CALLBACK_URL=http://your_domain_or_ip_here/callbacks
MPESA_CALLBACK_SECRET=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
EOF

# Run Migrations & Collect Static Files
python manage.py migrate --noinput
python manage.py collectstatic --noinput
```

---

## Step 5: Configure Gunicorn Systemd Service
Create a systemd service file to keep Gunicorn running in the background:
```bash
sudo nano /etc/systemd/system/zenpos.service
```
Paste this configuration (replace paths if needed):
```ini
[Unit]
Description=ZenPos Gunicorn Daemon
After=network.target postgresql.service

[Service]
User=ubuntu
WorkingDirectory=/home/ubuntu/zenpos/apps/api
ExecStart=/home/ubuntu/zenpos/apps/api/venv/bin/gunicorn --access-logfile - --workers 3 --bind 127.0.0.1:8000 config.wsgi:application
Restart=always

[Install]
WantedBy=multi-user.target
```
Enable and start the service:
```bash
sudo systemctl daemon-reload
sudo systemctl start zenpos
sudo systemctl enable zenpos
```

---

## Step 6: Build Frontend & Configure Nginx
Build the React frontend:
```bash
cd /home/ubuntu/zenpos/frontend
npm install
npm run build
```

Configure Nginx reverse proxy:
```bash
sudo nano /etc/nginx/sites-available/zenpos
```
Paste this configuration (replace `your_domain_or_ip_here`):
```nginx
server {
    listen 80;
    server_name your_domain_or_ip_here;

    client_max_body_size 20M;

    # Backend API & Admin & Callbacks
    location /api/ {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    location /admin/ {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }

    location /callbacks/ {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }

    location /healthz/ {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
    }

    location /static/ {
        alias /home/ubuntu/zenpos/apps/api/staticfiles/;
    }

    # Frontend React SPA
    location / {
        root /home/ubuntu/zenpos/frontend/dist;
        try_files $uri $uri/ /index.html;
    }
}
```

Enable the site and restart Nginx:
```bash
sudo ln -s /etc/nginx/sites-available/zenpos /etc/nginx/sites-enabled/
sudo nginx -t
sudo systemctl restart nginx
```

---
*Your ZenPos instance is now live and fully operational on your Oracle Cloud VPS!*
