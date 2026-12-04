# The door screen's option matrix, one search after another on one GPU:
#   sh door_matrix.sh W H SECONDS MISS "OPTIONS" ["OPTIONS"]...
# each OPTIONS a door_gpu.py search argument list, e.g. "--phase 32 --mat 4 --deep 1".
W=$1; H=$2; S=$3; MISS=$4; shift 4
for o in "$@"; do
  echo "RUN $W x $H $o"
  python3 door_gpu.py search --geo $W $H 4 --seconds $S --miss $MISS --chains 41984 $o || exit 1
done
