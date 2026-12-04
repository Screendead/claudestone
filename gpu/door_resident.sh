# One chunk of the resident door search (door_resident.py picks its arguments). Exit 255 is
# remote_keep's "start again", so a chunk that ends well starts the next one; a failure ends the job.
python3 door_gpu.py search "$@" || exit 1
exit 255
