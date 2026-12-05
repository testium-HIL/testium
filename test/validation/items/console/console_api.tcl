proc roundtrip {name word} {
    tm::console_writeln $name "echo $word"
    lassign [tm::console_read_until $name $word 5] found text
    tm::console_read $name 1
    return [tm::bool $found]
}
