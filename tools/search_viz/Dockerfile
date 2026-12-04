# The G3 refill search as a self-contained service: `docker compose up -d --build` in this folder, on a PC with an
# NVIDIA GPU and Docker (README.md). No Minecraft: redsim's probe (for what G3 flags) and g3ref (the case
# compiler) are built from redsim/ here, and CuPy brings its own CUDA toolkit; the GPU driver comes from the host.
FROM rust:1-bookworm AS redsim
WORKDIR /src/redsim
COPY redsim/Cargo.toml redsim/Cargo.lock ./
COPY redsim/src ./src
RUN cargo build --release --bin probe --bin g3ref

FROM python:3.12-slim-bookworm
COPY gpu/requirements.txt /app/search/requirements.txt
RUN pip install --no-cache-dir -r /app/search/requirements.txt
COPY --from=redsim /src/redsim/target/release/probe /src/redsim/target/release/g3ref /app/search/
COPY gpu/g3.h gpu/g3case.py gpu/cudaenv.py gpu/g3_search.py gpu/g3_search_resident.py gpu/g3_search_resident.sh /app/search/
COPY tools/search_viz /app/tools/search_viz
# a clone made on Windows may have CRLF line endings, which sh cannot run
RUN sed -i 's/\r$//' /app/search/*.sh /app/tools/search_viz/start.sh
ENV PYTHONPATH=/app PYTHONUNBUFFERED=1
WORKDIR /app
EXPOSE 8765
CMD ["sh", "/app/tools/search_viz/start.sh"]
