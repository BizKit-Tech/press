# Local development image for Press: tooling only (Python, Node, bench, system libs).
# The bench itself lives on the host and is bind-mounted; see docker-compose.yml.
FROM debian:bookworm-slim

ENV LANG=en_US.UTF-8 \
	LC_ALL=en_US.UTF-8 \
	DEBIAN_FRONTEND=noninteractive

RUN apt-get update \
	&& apt-get install --no-install-recommends -y \
	# Frappe framework
	git \
	mariadb-client \
	default-libmysqlclient-dev \
	pkg-config \
	gettext-base \
	wget \
	curl \
	ca-certificates \
	# PDF
	libssl-dev \
	fonts-cantarell \
	xfonts-75dpi \
	xfonts-base \
	# weasyprint
	libpango-1.0-0 \
	libharfbuzz0b \
	libpangoft2-1.0-0 \
	libpangocairo-1.0-0 \
	# Press (pycups, as installed in CI)
	libcups2-dev \
	# Working inside the container
	locales \
	build-essential \
	cron \
	vim \
	nano \
	less \
	sudo \
	iputils-ping \
	net-tools \
	bash-completion \
	redis-tools \
	rlwrap \
	ssh-client \
	# Python build (pyenv) and wheels
	make \
	libbz2-dev \
	libffi-dev \
	liblcms2-dev \
	libldap2-dev \
	libmariadb-dev \
	libsasl2-dev \
	libtiff-dev \
	libwebp-dev \
	libpq-dev \
	libsqlite3-dev \
	zlib1g-dev \
	libreadline-dev \
	libncurses5-dev \
	libncursesw5-dev \
	xz-utils \
	tk-dev \
	liblzma-dev \
	llvm \
	&& rm -rf /var/lib/apt/lists/*

RUN sed -i -e 's/# en_US.UTF-8 UTF-8/en_US.UTF-8 UTF-8/' /etc/locale.gen \
	&& dpkg-reconfigure --frontend=noninteractive locales

# wkhtmltopdf (patched Qt build), per architecture
ARG WKHTMLTOPDF_VERSION=0.12.6.1-3
RUN ARCH="$(dpkg --print-architecture)" \
	&& file="wkhtmltox_${WKHTMLTOPDF_VERSION}.bookworm_${ARCH}.deb" \
	&& wget -q "https://github.com/wkhtmltopdf/packaging/releases/download/${WKHTMLTOPDF_VERSION}/${file}" \
	&& apt-get update \
	&& apt-get install --no-install-recommends -y "./${file}" \
	&& rm "${file}" \
	&& rm -rf /var/lib/apt/lists/*

# User matching the host UID/GID so files in the mounted repo keep their owner
ARG UID=1000
ARG GID=1000
ENV HOME_DIR=/home/frappe
# (macOS hosts have GID 20, which already exists in Debian as "dialout": reuse it)
RUN (getent group "${GID}" >/dev/null || groupadd -g "${GID}" frappe) \
	&& useradd --no-log-init -m -u "${UID}" -g "${GID}" -G sudo -s /bin/bash frappe \
	&& echo "frappe ALL=(ALL) NOPASSWD: ALL" >> /etc/sudoers

USER frappe
WORKDIR ${HOME_DIR}

# Python via pyenv
ENV PYTHON_VERSION=3.11.9 \
	PYENV_ROOT=${HOME_DIR}/.pyenv \
	PIP_ROOT_USER_ACTION=ignore
ENV PATH=${PYENV_ROOT}/shims:${PYENV_ROOT}/bin:${HOME_DIR}/.local/bin:${PATH}
RUN curl -fsSL https://pyenv.run | bash \
	&& pyenv install "${PYTHON_VERSION}" \
	&& pyenv global "${PYTHON_VERSION}" \
	&& pip install --no-cache-dir --user frappe-bench \
	&& echo 'eval "$(pyenv init -)"' >> ~/.bashrc

# Node via nvm
ENV NODE_VERSION=18.20.4 \
	NVM_DIR=${HOME_DIR}/.nvm
ENV PATH=${NVM_DIR}/versions/node/v${NODE_VERSION}/bin:${PATH}
RUN curl -fsSL https://raw.githubusercontent.com/nvm-sh/nvm/v0.39.7/install.sh | bash \
	&& . "${NVM_DIR}/nvm.sh" \
	&& nvm install "${NODE_VERSION}" \
	&& nvm alias default "${NODE_VERSION}" \
	&& npm install -g yarn \
	&& rm -rf "${NVM_DIR}/.cache"

RUN mkdir -p ${HOME_DIR}/frappe-bench
WORKDIR ${HOME_DIR}/frappe-bench

EXPOSE 8000 9000 8080
