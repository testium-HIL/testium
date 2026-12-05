proc add_rows {name} {
    tm::add_data $name [tm::dict {v 1.5}]
    tm::add_data $name [tm::dict [dict create v [tm::list {2.5 3.5}]]]
    return 0
}
