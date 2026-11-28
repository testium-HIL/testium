tm = require("tm")

local module = {}

function module.add_rows(name)
    tm.add_data(name, {v = 1.5})
    tm.add_data(name, {v = {2.5, 3.5}})
    return 0
end

return module
