tm = require("tm")

local module = {}

function module.roundtrip(name, word)
    tm.console_writeln(name, "echo " .. word)
    local res = tm.console_read_until(name, word, 5)
    tm.console_read(name, true)
    return res[1]
end

return module
