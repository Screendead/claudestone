# One chunk of the resident G3 search (g3_search_resident.py picks its arguments): about 600 s, so the
# GPU lock passes to other GPU jobs between chunks. Exit 255 is remote_keep's "start again"; DONE ends it.
[ "$1" = DONE ] && exit 0
echo "chunk $1 $2"
python3 g3_search.py "$1.txt" "$1.g3" --k "$2" --first "$3" --draws "$4" --budget "$5" --seconds 600 --feed 1 ${6:+--lane "$6"} || exit 1
exit 255
