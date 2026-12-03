module halfadder (a,
    b,
    clk,
    cout,
    sum);
 input a;
 input b;
 input clk;
 output cout;
 output sum;

 wire a_n;
 wire b_n;
 wire clknet_0_clk;
 wire clknet_1_0__leaf_clk;
 wire clknet_1_1__leaf_clk;
 wire cout_n;
 wire sum_n;

 DFFHQNx1_ASAP7_75t_R a_r (.CLK(clknet_1_0__leaf_clk),
    .D(a),
    .QN(a_n));
 DFFHQNx1_ASAP7_75t_R b_r (.CLK(clknet_1_1__leaf_clk),
    .D(b),
    .QN(b_n));
 DFFHQNx1_ASAP7_75t_R c_r (.CLK(clknet_1_1__leaf_clk),
    .D(cout_n),
    .QN(cout));
 BUFx4_ASAP7_75t_R clkbuf_0_clk (.A(clk),
    .Y(clknet_0_clk));
 BUFx4_ASAP7_75t_R clkbuf_1_0__f_clk (.A(clknet_0_clk),
    .Y(clknet_1_0__leaf_clk));
 BUFx4_ASAP7_75t_R clkbuf_1_1__f_clk (.A(clknet_0_clk),
    .Y(clknet_1_1__leaf_clk));
 DFFHQNx1_ASAP7_75t_R s_r (.CLK(clknet_1_0__leaf_clk),
    .D(sum_n),
    .QN(sum));
 OR2x2_ASAP7_75t_R u_or (.A(a_n),
    .B(b_n),
    .Y(cout_n));
 XNOR2x1_ASAP7_75t_R u_xnor (.B(b_n),
    .Y(sum_n),
    .A(a_n));
endmodule
