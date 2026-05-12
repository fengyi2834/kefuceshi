# Ubuntu Server Deploy 666666

## 1. Prepare DNS

- Point your domain `A` record to the server public IP.
- Wait for DNS to resolve before opening the site.

## 2. Upload project

Example target path:

```bash
mkdir -p /opt/mvp666666
cd /opt/mvp666666
```

Upload the whole project directory to `/opt/mvp666666`.

## 3. Edit server env

Edit:

```bash
cd /opt/mvp666666
nano .env.server666666
```

Required values:

- `SERVER_NAME=your-domain.com`
- `APP_PUBLIC_BASE_URL=https://your-domain.com` if you will add HTTPS later, otherwise `http://your-domain.com`
- `ADMIN_ACCESS_TOKEN=` a long random string
- `OPENAI_API_KEY=` and `CS_API_KEY=` your working key
- `BASIC_AUTH_USER=` login user for the whole site
- `BASIC_AUTH_PASSWORD=` login password for the whole site

## 4. Install Docker

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg
echo \
  "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu \
  $(. /etc/os-release && echo \"$VERSION_CODENAME\") stable" | \
  sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
```

## 5. Start the stack

```bash
cd /opt/mvp666666
chmod +x scripts/server-up-666666.sh scripts/server-down-666666.sh
sudo ./scripts/server-up-666666.sh
```

## 6. Open firewall / security group

Open:

- `80/tcp`
- `22/tcp`

Do not open:

- `8787`

## 7. Verify

```bash
docker ps
curl -I http://127.0.0.1/
curl -I http://your-domain.com/
```

## 8. Optional HTTPS

After HTTP works, add HTTPS with your preferred method:

- Volcengine load balancer + certificate
- Nginx on host + certbot
- Replace the current nginx container with a TLS proxy such as Caddy

## Notes

- This project is an internal service console, not a public anonymous chat page.
- Basic auth is intentionally added in front of the whole site.
- Rotate any API key that was ever shown in screenshots or chat logs.
