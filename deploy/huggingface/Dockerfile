# Compass on Hugging Face Spaces (Docker). This Space holds only this file and its
# README: the code comes from GitHub, and the timetable and suburb list are built from
# public downloads while the image builds. API keys are Space secrets, read at run time.
FROM python:3.13-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates \
 && rm -rf /var/lib/apt/lists/*

# Spaces run containers as user 1000.
RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user \
    PATH=/home/user/.local/bin:$PATH \
    PYTHONUNBUFFERED=1
WORKDIR /home/user/app

# Change COMPASS_REF to a tag or commit to pin a version.
ARG COMPASS_REF=main
RUN git clone --depth 1 --branch "$COMPASS_REF" https://github.com/Mohit1473/compass.git . \
 && pip install --no-cache-dir --user -r requirements.txt

ENV COMPASS_DATA_DIR=/home/user/app/data
# PTV's Metro and V/Line timetable (about 200 MB download) and the ABS suburb list.
# Rebuild the Space (Settings > Factory reboot) to pick up a newer timetable.
RUN python -m compass.build --download \
 && python -m compass.places download

# Listen on every interface inside the container (Spaces forward port 7860), trust the
# Spaces proxy for visitor addresses (used only for rate limits), and allow the page to
# be shown inside huggingface.co.
ENV HOST=0.0.0.0 \
    PORT=7860 \
    COMPASS_TRUST_PROXY=1 \
    COMPASS_FRAME_ANCESTORS="'self' https://huggingface.co"
EXPOSE 7860
CMD ["python", "-m", "compass.web"]
